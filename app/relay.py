"""Relay: every internet request is turned into a job that the Firefox extension
performs (so it goes through the browser's VPN) and answers.

`install_into_portablemc()` must run before `portablemc.auth`, `portablemc.standard`
or `portablemc.fabric` are imported: they bind `http_request` at import time.
"""
import base64
import hashlib
import os
import queue
import threading
import time
import uuid
import urllib.parse
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Dict, Optional, Tuple

DOWNLOAD_THREADS = 8  # (kept for older callers; the live limit is parallel())
DEFAULT_PARALLEL = 16  # measured: 24 at once ≈ 2× faster than 6 for many small files
_PARALLEL = [DEFAULT_PARALLEL]  # downloads at once through Firefox; config.json "parallel"


def parallel() -> int:
    return _PARALLEL[0]


def set_parallel(n) -> None:
    if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= 32:
        raise ValueError("Parallel downloads must be a number from 1 to 32")
    _PARALLEL[0] = n
DOWNLOAD_TIMEOUT = 600.0
MIN_DOWNLOAD_SPEED = 32 * 1024  # bytes/s assumed for big files over a slow VPN
CONNECTED_WINDOW = 30.0

NOT_CONNECTED_MSG = ("Firefox helper extension not connected — open Firefox with the "
                     "MC Helper extension loaded and keep it open (or, without the extension, turn on "
                     "\"Direct connection\" in Settings)")
DIRECT_AGENT = "MCHelper/1.0 (+direct)"


class RelayError(Exception):
    pass


class Collected(Exception):
    """Raised instead of downloading while collecting a download list."""


_collect = threading.local()


class collecting:
    """`with relay.collecting() as entries:` — downloads become a list instead (for
    'Download elsewhere'); files already in the download cache are left out."""

    def __enter__(self):
        self.entries = []
        _collect.entries = self.entries
        return self.entries

    def __exit__(self, *exc):
        _collect.entries = None
        return False


class Meter:
    """Live byte counter for one progress bar: finished bytes + bytes still arriving."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.begin(0)

    def begin(self, total: int) -> None:
        with self._lock:
            self.total = max(int(total or 0), 0)
            self.done = 0
            self.inflight: Dict[str, int] = {}
            self._samples = [(time.time(), 0)]

    def expect(self, more: int) -> None:
        with self._lock:
            self.total += max(int(more or 0), 0)

    def _sample(self) -> None:
        now = time.time()
        current = self.done + sum(self.inflight.values())
        self._samples.append((now, current))
        while len(self._samples) > 2 and now - self._samples[0][0] > 3.0:
            self._samples.pop(0)

    def update(self, job_id: str, received: int) -> None:
        with self._lock:
            self.inflight[job_id] = int(received)
            self._sample()

    def finish(self, job_id: str, size: int) -> None:
        with self._lock:
            self.inflight.pop(job_id, None)
            self.done += int(size)
            self._sample()

    def snapshot(self) -> dict:
        with self._lock:
            current = self.done + sum(self.inflight.values())
            (t0, b0) = self._samples[0]
            dt = time.time() - t0
            speed = (current - b0) / dt if dt > 0.2 else 0.0
            return {"done": current, "total": max(self.total, current) if self.total else 0, "speed": speed}


GAME_METER = Meter()      # Play: game files, libraries, Java
CONTENT_METER = Meter()   # mods, resource packs, shaders, data packs, modpacks


# Lanes: who a request is for, so one Stop button doesn't cancel the other's downloads.
#   "game": Play (game files, sign-in check)   "content": the download queue
#   "ui": everything else (searching, details pages…) — never cancelled.
LANES = ("game", "content")
_lane = threading.local()


def current_lane() -> str:
    return getattr(_lane, "name", "ui")


class lane:
    """`with relay.lane("game"):` — requests made in this thread belong to that lane."""

    def __init__(self, name: str) -> None:
        self.name = name

    def __enter__(self):
        self.prev = getattr(_lane, "name", None)
        _lane.name = self.name
        return self

    def __exit__(self, *exc):
        _lane.name = self.prev


class Relay:
    """A job queue between the local program (submit) and the extension (next_job/complete)."""

    def __init__(self, connected_window: float = CONNECTED_WINDOW) -> None:
        self._jobs: "queue.Queue[dict]" = queue.Queue()
        self._pending: Dict[str, dict] = {}
        self._lock = threading.Lock()
        self.connected_window = connected_window
        self.last_seen = 0.0
        self._cancelled: set = set()

    # -- Stop buttons -------------------------------------------------------
    def cancel(self, name: str) -> None:
        """Fail every waiting/running request of one lane with "Stopped", and refuse new
        ones in that lane until reset_cancel(name)."""
        with self._lock:
            self._cancelled.add(name)
            mine = [(jid, slot) for jid, slot in self._pending.items() if slot.get("lane") == name]
            for jid, _slot in mine:
                del self._pending[jid]  # the extension skips jobs nobody waits for any more
        for _jid, slot in mine:
            slot["result"] = RelayError("Stopped")
            slot["event"].set()

    def cancel_all(self) -> None:
        for name in LANES:
            self.cancel(name)

    def cancelled(self, name: Optional[str] = None) -> bool:
        return (name or current_lane()) in self._cancelled

    def reset_cancel(self, name: Optional[str] = None) -> None:
        with self._lock:
            if name is None:
                self._cancelled.clear()
            else:
                self._cancelled.discard(name)

    def heartbeat(self) -> None:
        self.last_seen = time.time()

    def connected(self) -> bool:
        """Can requests be made? (The extension is there, or Direct connection is on.)"""
        return self.direct or self.extension_seen()

    def extension_seen(self) -> bool:
        return time.time() - self.last_seen < self.connected_window

    # -- Direct connection (Settings): no Firefox, no VPN --------------------
    direct = False

    def _direct(self, method: str, url: str, headers: dict, body: Optional[bytes],
                timeout: float, meter: Optional["Meter"]) -> Tuple[int, dict, bytes]:
        """Make the request from this program, straight out (as a normal launcher would).

        The network part runs on a helper thread so a Stop answers at once, even while a
        slow connection is stuck in the middle of a read."""
        my_lane = current_lane()
        done = threading.Event()
        box: dict = {}

        def fetch():
            try:
                box["result"] = self._direct_fetch(method, url, headers, body, timeout, meter, my_lane)
            except BaseException as e:  # noqa: BLE001 — handed back to the waiting thread
                box["error"] = e
            finally:
                done.set()
        threading.Thread(target=fetch, daemon=True).start()
        while not done.wait(0.25):
            if my_lane in self._cancelled:
                raise RelayError("Stopped")  # the helper notices too and drops the connection
        if "error" in box:
            raise box["error"]
        return box["result"]

    def _direct_fetch(self, method, url, headers, body, timeout, meter, my_lane):
        import urllib.error
        import urllib.request
        job_id = uuid.uuid4().hex
        h = {k: v for k, v in (headers or {}).items() if k.lower() not in ("host", "content-length", "connection")}
        h.setdefault("User-Agent", DIRECT_AGENT)
        req = urllib.request.Request(url, body, h, method=method)
        try:
            try:
                res = urllib.request.urlopen(req, timeout=min(timeout, 120))
            except urllib.error.HTTPError as e:
                res = e
            with res:
                chunks, got = [], 0
                while True:
                    if my_lane in self._cancelled:
                        raise RelayError("Stopped")
                    # read1: whatever has arrived (up to 256 KB), so a slow line still
                    # checks for Stop and shows progress often
                    chunk = res.read1(256 * 1024) if hasattr(res, "read1") else res.read(256 * 1024)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    got += len(chunk)
                    if meter is not None:
                        meter.update(job_id, got)
                data = b"".join(chunks)
                out_headers = {k.lower(): v for k, v in res.headers.items()}
                out_headers["x-final-url"] = res.geturl() if hasattr(res, "geturl") else url
                status = res.status if hasattr(res, "status") else res.code
        except RelayError:
            if meter is not None:
                meter.finish(job_id, 0)
            raise
        except (OSError, ValueError) as e:  # no connection, timeout, bad address…
            if meter is not None:
                meter.finish(job_id, 0)
            reason = getattr(e, "reason", e)
            raise RelayError(f"Direct connection failed: {reason} ({urllib.parse.urlsplit(url).hostname})")
        if meter is not None:
            meter.finish(job_id, len(data))
        return status, out_headers, data

    def submit(self, method: str, url: str, headers: dict, body: Optional[bytes],
               timeout: float = 120.0, meter: Optional["Meter"] = None) -> Tuple[int, dict, bytes]:
        """Queue a request for the extension and wait for its answer.

        Fails at once if the extension isn't connected, and as soon as it goes silent.
        `timeout` counts from when the extension picks the job up, not from queueing.
        """
        my_lane = current_lane()
        if my_lane in self._cancelled:
            raise RelayError("Stopped")
        if self.direct:
            return self._direct(method, url, headers, body, timeout, meter)
        if not self.connected():
            raise RelayError(NOT_CONNECTED_MSG)
        job_id = uuid.uuid4().hex
        slot = {"event": threading.Event(), "result": None, "picked": None, "meter": meter, "lane": my_lane}
        with self._lock:
            self._pending[job_id] = slot
        self._jobs.put({
            "id": job_id,
            "method": method,
            "url": url,
            "headers": dict(headers or {}),
            "body_b64": base64.b64encode(body).decode("ascii") if body is not None else None,
        })
        while not slot["event"].wait(0.25):
            picked = slot["picked"]
            if not self.connected():
                error = RelayError(NOT_CONNECTED_MSG)
            elif picked is not None and time.time() - picked > timeout:
                error = RelayError(f"timed out waiting for Firefox: {method} {url}")
            else:
                continue
            with self._lock:
                self._pending.pop(job_id, None)
            raise error
        result = slot["result"]
        if meter is not None:
            meter.finish(job_id, len(result[2]) if not isinstance(result, RelayError) else 0)
        if isinstance(result, RelayError):
            raise result
        return result

    def next_job(self, wait: float) -> Optional[dict]:
        """Called by the extension (long-poll). Returns a job or None."""
        self.last_seen = time.time()
        deadline = time.time() + wait
        try:
            while True:
                remaining = max(0.0, deadline - time.time())
                job = self._jobs.get(timeout=remaining) if remaining > 0 else self._jobs.get_nowait()
                with self._lock:
                    slot = self._pending.get(job["id"])
                    if slot is not None:
                        slot["picked"] = time.time()
                if slot is not None:
                    return job
                # Submitter already gave up on this job; skip it.
        except queue.Empty:
            return None
        finally:
            self.last_seen = time.time()

    def progress(self, job_id: str, received: int) -> bool:
        """The extension reports bytes received so far for a job still downloading.
        False if nobody wants that job any more (Stop): the extension then cancels it."""
        self.heartbeat()
        with self._lock:
            slot = self._pending.get(job_id)
            if slot is not None:
                slot["picked"] = time.time()  # still moving: restart the stall timer
        if slot is not None and slot["meter"] is not None:
            slot["meter"].update(job_id, received)
        return slot is not None

    def next_jobs(self, wait: float, max_jobs: int) -> list:
        """Long-poll for one job, then take up to max_jobs - 1 more already waiting."""
        first = self.next_job(wait)
        if first is None:
            return []
        jobs = [first]
        while len(jobs) < max_jobs:
            job = self.next_job(0)
            if job is None:
                break
            jobs.append(job)
        return jobs

    def _resolve(self, job_id: str, result) -> bool:
        self.heartbeat()
        with self._lock:
            slot = self._pending.pop(job_id, None)
        if slot is None:
            return False
        slot["result"] = result
        slot["event"].set()
        return True

    def complete(self, job_id: str, status: int, headers: dict, body: bytes) -> bool:
        return self._resolve(job_id, (int(status), dict(headers or {}), body))

    def fail(self, job_id: str, message: str) -> bool:
        return self._resolve(job_id, RelayError(message))


RELAY = Relay()


# ---------------------------------------------------------------------------
# PortableMC integration
# ---------------------------------------------------------------------------

def _make_http_request():
    from urllib.error import URLError
    import portablemc.http as pmc_http

    def http_request(method: str, url: str, *,
                     data: Optional[bytes] = None,
                     headers: Optional[dict] = None,
                     accept: Optional[str] = None,
                     content_type: Optional[str] = None):
        headers = dict(headers or {})
        if accept is not None:
            headers["Accept"] = accept
        if content_type is not None:
            headers["Content-Type"] = content_type
        cached = _SHORT_CACHE.get(url) if method == "GET" and url in SHORT_CACHE_URLS else None
        if cached and time.time() - cached[0] < SHORT_CACHE_SECONDS:
            status, res_headers, body = cached[1]  # asked moments ago: skip a trip through Firefox
        else:
            try:
                status, res_headers, body = RELAY.submit(method, url, headers, data)
            except RelayError as error:
                raise pmc_http.HttpError(pmc_http.HttpResponse(None), method, url, URLError(str(error)))
            if method == "GET" and url in SHORT_CACHE_URLS and status == 200:
                _SHORT_CACHE[url] = (time.time(), (status, res_headers, body))
        res = pmc_http.HttpResponse(None)
        res.status, res.headers, res.data = status, res_headers, body
        if not 200 <= status < 300:
            raise pmc_http.HttpError(res, method, url, URLError(f"HTTP {status}"))
        return res

    return http_request


# Lists that change rarely: reuse an answer for a few minutes so clicking Play again is quicker.
SHORT_CACHE_URLS = {"https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"}
SHORT_CACHE_SECONDS = 600
_SHORT_CACHE: dict = {}


def download_timeout(size: Optional[int]) -> float:
    if not size:
        return DOWNLOAD_TIMEOUT
    return max(DOWNLOAD_TIMEOUT, size / MIN_DOWNLOAD_SPEED)


def _take_named(entry) -> bool:
    import store
    digest = store.by_name(urllib.parse.unquote(entry.url.rsplit("/", 1)[-1]), entry.size)
    return bool(digest) and store.take(digest, entry.dst)


def _fetch_entry(thread_id: int, entry):
    from portablemc.download import DownloadResultError, DownloadResultProgress

    def error(code, origin=None):
        return DownloadResultError(thread_id, entry, code, origin)

    import store
    dst = entry.dst
    if store.take(entry.sha1, dst) or (not entry.sha1 and _take_named(entry)):
        # Downloaded elsewhere and given back: no need to go through Firefox.
        if entry.executable:
            dst.chmod(0o755)
        GAME_METER.finish(f"cache-{id(entry)}", entry.size or 0)
        return DownloadResultProgress(thread_id, entry, entry.size or 0, 0.0, True)
    try:
        status, _headers, body = RELAY.submit("GET", entry.url, {}, None, timeout=download_timeout(entry.size),
                                              meter=GAME_METER)
    except RelayError as e:
        return error(DownloadResultError.CONNECTION, e)
    if status == 404:
        return error(DownloadResultError.NOT_FOUND)
    if status != 200:
        return error(DownloadResultError.CONNECTION, RelayError(f"HTTP {status} for {entry.url}"))
    if entry.size is not None and len(body) != entry.size:
        return error(DownloadResultError.INVALID_SIZE)
    if entry.sha1 is not None and hashlib.sha1(body).hexdigest() != entry.sha1:
        return error(DownloadResultError.INVALID_SHA1)

    dst = entry.dst
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(dst.name + ".part")
    part.write_bytes(body)
    os.replace(part, dst)
    if entry.executable:
        dst.chmod(0o755)
    return DownloadResultProgress(thread_id, entry, len(body), 0.0, True)


def _download(self, threads_count: int, *, partial_progress: bool = False):
    """Replacement for DownloadList.download: same results, fetched through the relay."""
    entries = [raw.entry for raw in self.entries]
    if not entries or threads_count < 1:
        return
    collected = getattr(_collect, "entries", None)
    if collected is not None:
        import store
        for e in entries:
            if store.has(e.sha1):
                continue
            collected.append({"url": e.url, "sha1": e.sha1, "size": e.size,
                              "name": urllib.parse.unquote(e.url.rsplit("/", 1)[-1]) or e.dst.name})
        raise Collected()
    workers = min(len(entries), parallel())
    my_lane = current_lane()

    def fetch(i, e):
        with lane(my_lane):  # worker threads download for the same Stop button
            return _fetch_entry(i, e)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(fetch, i % workers, e) for i, e in enumerate(entries)]
        for count, future in enumerate(as_completed(futures), start=1):
            yield count, future.result()


_installed = False


def install_into_portablemc() -> None:
    global _installed
    if _installed:
        return
    import portablemc.http as pmc_http
    import portablemc.download as pmc_download
    pmc_http.http_request = _make_http_request()
    pmc_download.DownloadList.download = _download
    _installed = True
