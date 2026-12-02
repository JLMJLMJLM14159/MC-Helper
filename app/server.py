"""MC Helper local server: serves the page, the relay endpoints for the Firefox
extension, and the small JSON API the page uses."""
import json
import os
import sys
import zipfile
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple
from urllib.parse import urlsplit

# The Windows embeddable Python ignores the script's folder; add it ourselves.
APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import relay  # noqa: E402
import logbuf  # noqa: E402

relay.install_into_portablemc()  # before anything imports portablemc.auth/standard/fabric

import config  # noqa: E402

LONG_POLL_SECONDS = 25.0
# Files the page loads: bundled open-source libraries, and the page's own extra script.
VENDOR_FILES = {"marked.umd.js": "vendor/marked.umd.js", "purify.min.js": "vendor/purify.min.js",
                "skinview3d.bundle.js": "vendor/skinview3d.bundle.js", "skinbox.js": "skinbox.js",
                "features.js": "features.js"}
MAX_BODY = 512 * 1024 * 1024

# API registry: (method, path) -> fn(query: dict, body: dict) -> (status, json-able)
ApiFn = Callable[[dict, dict], Tuple[int, object]]
API: Dict[Tuple[str, str], ApiFn] = {}
# Extra state providers merged into /api/state.
STATE_PROVIDERS: list = []
# Called with the raw query string when the Microsoft sign-in page reports back.
AUTH_CALLBACK: list = []
# Raw uploads: (method, path) -> fn(query: dict, stream, length: int) -> (status, json-able).
# The body isn't read into memory first, so these can be any size.
RAW_API: Dict[Tuple[str, str], Callable] = {}
# Access-key lock: fns returning None (allowed) or the reason this copy is locked.
ACCESS_GATE: list = []
# Page actions that work while locked: signing in, the log, and entering a key.
OPEN_PATHS = {"/api/login", "/api/login/complete", "/api/log", "/api/log/clear", "/api/access/key",
              "/api/accounts", "/api/accounts/use", "/api/accounts/forget"}


def api(method: str, path: str):
    def deco(fn: ApiFn) -> ApiFn:
        API[(method, path)] = fn
        return fn
    return deco


def raw_api(method: str, path: str):
    def deco(fn):
        RAW_API[(method, path)] = fn
        return fn
    return deco


@api("GET", "/api/log")
def get_log(query, body):
    try:
        after = int(query.get("after") or 0)
    except ValueError:
        after = 0
    return 200, {"lines": logbuf.since(after)}


@api("GET", "/api/downloads")
def get_downloads(query, body):
    import history
    return 200, history.summary()


@api("POST", "/api/log/page")
def post_log_page(query, body):
    """Problems the page itself runs into (e.g. no 3D), so they show in the Log tab."""
    logbuf.add("helper", "Page: " + str(body.get("text", ""))[:500], "error")
    return 200, {"ok": True}


@api("POST", "/api/log/clear")
def post_log_clear(query, body):
    logbuf.clear()
    return 200, {"ok": True}


SWITCHES = ("mojang_relay", "minimize_on_launch", "direct")  # on/off settings kept in config.json


def _settings() -> dict:
    cfg = config.load_config()
    return dict({"parallel": relay.parallel(), "has_github_token": bool(cfg.get("github_token")),
                 "search_source": "curseforge" if cfg.get("search_source") == "curseforge" else "modrinth"},
                **{k: bool(cfg.get(k)) for k in SWITCHES})


@api("GET", "/api/settings")
def get_settings(query, body):
    return 200, _settings()


@api("POST", "/api/settings")
def post_settings(query, body):
    try:
        cfg = config.load_config()
        if "parallel" in body:
            relay.set_parallel(body["parallel"])
            cfg["parallel"] = relay.parallel()
        for k in SWITCHES:
            if k in body:
                cfg[k] = bool(body[k])
        if "search_source" in body:
            cfg["search_source"] = "curseforge" if body["search_source"] == "curseforge" else "modrinth"
        config.save_config(cfg)
        if "direct" in body and relay.RELAY.direct != cfg["direct"]:
            relay.RELAY.direct = cfg["direct"]
            logbuf.add("helper", "Direct connection on: downloads and sign-in go straight out, not through Firefox"
                       if cfg["direct"] else "Direct connection off: back to going through Firefox (and your VPN)")
    except ValueError as e:
        return 400, {"error": str(e)}
    return 200, _settings()


_was_connected = [None]


def _note_connection(now: bool) -> None:
    if _was_connected[0] is not now:
        if _was_connected[0] is not None or now:
            logbuf.add("helper", "Firefox extension connected" if now else "Firefox extension disconnected",
                       "info" if now else "error")
        _was_connected[0] = now


class Handler(BaseHTTPRequestHandler):
    server_version = "MCHelper/0.1"
    relay_obj = relay.RELAY

    def log_message(self, fmt, *args):
        pass

    # -- guards ---------------------------------------------------------
    def _allowed_hosts(self):
        port = self.server.server_address[1]
        return {f"127.0.0.1:{port}", f"localhost:{port}"}

    def _guard(self) -> bool:
        """Only our page and our extension may use /api and /relay."""
        if self.headers.get("X-MC-Helper") != "1" or self.headers.get("Host") not in self._allowed_hosts():
            self._send(403, b"forbidden", "text/plain")
            return False
        origin = self.headers.get("Origin")
        if origin and not (origin.startswith("moz-extension://")
                           or origin in {f"http://{h}" for h in self._allowed_hosts()}):
            self._send(403, b"forbidden", "text/plain")
            return False
        return True

    # -- helpers --------------------------------------------------------
    def _send(self, status: int, body: bytes = b"", ctype: Optional[str] = None, extra: Optional[dict] = None):
        self.send_response(status)
        if ctype:
            self.send_header("Content-Type", ctype)
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (extra or {}):
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if body:
            self.wfile.write(body)

    def _json(self, status: int, obj):
        self._send(status, json.dumps(obj).encode("utf-8"), "application/json")

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise ValueError("body too large")
        return self.rfile.read(length) if length else b""

    # -- routes ---------------------------------------------------------
    def do_OPTIONS(self):
        # Never approve CORS preflights: foreign pages can't send X-MC-Helper.
        self._send(403, b"", None)

    # -- the game's Mojang requests (see mcapi.py) -----------------------
    def _as_proxy(self, method: str) -> bool:
        """Requests the game sends to us as its proxy. True if handled here."""
        if not self.path.startswith("http://"):
            return False
        import mcapi
        target = urlsplit(self.path)
        if target.hostname in ("127.0.0.1", "localhost") and (target.port or 80) == self.server.server_address[1]:
            self.path = target.path + (f"?{target.query}" if target.query else "")
            return False  # one of our own addresses: handle normally
        try:
            body = self._body()
        except ValueError:
            self._send(413)
            return True
        mcapi.handle_proxy(self, method, self.path, body)
        return True

    def _mcapi(self, method: str) -> bool:
        parts = urlsplit(self.path)
        if not parts.path.startswith("/mcapi/"):
            return False
        import mcapi
        try:
            body = self._body() if method != "GET" else b""
        except ValueError:
            self._send(413)
            return True
        mcapi.handle_api(self, method, parts.path, parts.query, body)
        return True

    def do_CONNECT(self):
        import mcapi
        mcapi.handle_connect(self)

    def do_PUT(self):
        if not (self._as_proxy("PUT") or self._mcapi("PUT")):
            self._send(405)

    def do_DELETE(self):
        if not (self._as_proxy("DELETE") or self._mcapi("DELETE")):
            self._send(405)

    def do_GET(self):
        if self._as_proxy("GET") or self._mcapi("GET"):
            return
        parts = urlsplit(self.path)
        path = parts.path
        if path in ("", "/"):
            if parts.query and AUTH_CALLBACK:
                for cb in AUTH_CALLBACK:
                    cb(parts.query)
                self._send(200, b"<!doctype html><meta charset=utf-8><title>Signed in</title>"
                                b"<p>Sign-in received. You can close this tab.</p>",
                           "text/html; charset=utf-8", {"Access-Control-Allow-Origin": "*"})
                return
            page = (APP_DIR / "web" / "index.html").read_bytes()
            self._send(200, page, "text/html; charset=utf-8", {
                "X-Frame-Options": "DENY",
                "Content-Security-Policy": "frame-ancestors 'none'"})
            return
        if path.startswith("/vendor/"):
            name = path[len("/vendor/"):]
            if name in VENDOR_FILES:
                self._send(200, (APP_DIR / "web" / VENDOR_FILES[name]).read_bytes(), "application/javascript; charset=utf-8")
            else:
                self._send(404, b"not found", "text/plain")
            return
        if path == "/icon":
            # <img> requests can't carry X-MC-Helper: check the address and that it's our own page asking.
            from urllib.parse import parse_qs
            import iconcache
            if self.headers.get("Host") not in self._allowed_hosts() or \
                    self.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                self._send(403, b"forbidden", "text/plain")
                return
            iconcache.serve(self, (parse_qs(parts.query).get("u") or [""])[0])
            return
        if not self._guard():
            return
        if path == "/relay/next":
            from urllib.parse import parse_qs
            q = parse_qs(parts.query)
            extra = {"X-Relay-Parallel": str(relay.parallel())}
            if "max" in q:  # extension 0.7+: one poller collects several jobs at once
                try:
                    max_jobs = max(1, min(64, int(q["max"][0])))
                except ValueError:
                    max_jobs = 1
                jobs = self.relay_obj.next_jobs(LONG_POLL_SECONDS, max_jobs)
                if jobs:
                    self._send(200, json.dumps({"jobs": jobs}).encode("utf-8"), "application/json", extra)
                else:
                    self._send(204, b"", None, extra)
                return
            job = self.relay_obj.next_job(LONG_POLL_SECONDS)
            if job is None:
                self._send(204, b"", None, extra)
            else:
                self._send(200, json.dumps(job).encode("utf-8"), "application/json", extra)
            return
        if path == "/api/state":
            state = {"extension_connected": self.relay_obj.connected(), "direct": bool(self.relay_obj.direct)}
            _note_connection(self.relay_obj.extension_seen())
            for provider in STATE_PROVIDERS:
                state.update(provider())
            import changes
            state["changes"] = changes.state()  # what happened lately (the page reloads just those parts)
            self._json(200, state)
            return
        self._api("GET", path, parts.query)

    def do_POST(self):
        if self._as_proxy("POST") or self._mcapi("POST"):
            return
        parts = urlsplit(self.path)
        path = parts.path
        if not self._guard():
            return
        raw = RAW_API.get(("POST", path))
        if raw is not None:
            self._raw(raw, parts.query)
            return
        try:
            body = self._body()
        except ValueError:
            self._send(413)
            return
        if path.startswith("/relay/progress/"):
            try:
                received = int(self.headers.get("X-Relay-Received") or 0)
            except ValueError:
                received = 0
            # 410: nobody wants this download any more (Stop) — the extension cancels it
            wanted = self.relay_obj.progress(path.rsplit("/", 1)[1], received)
            self._send(204 if wanted else 410)
            return
        if path == "/relay/ping":
            self.relay_obj.heartbeat()
            self._send(204)
            return
        if path.startswith("/relay/result/"):
            job_id = path.rsplit("/", 1)[1]
            status = int(self.headers.get("X-Relay-Status") or 0)
            try:
                headers = json.loads(self.headers.get("X-Relay-Headers") or "{}")
            except ValueError:
                headers = {}
            self.relay_obj.complete(job_id, status, headers, body)
            self._send(204)
            return
        if path.startswith("/relay/error/"):
            job_id = path.rsplit("/", 1)[1]
            self.relay_obj.fail(job_id, body.decode("utf-8", "replace") or "unknown error")
            self._send(204)
            return
        self._api("POST", path, parts.query, body)

    def _locked(self, path: str) -> bool:
        if path not in OPEN_PATHS:
            for gate in ACCESS_GATE:
                reason = gate()
                if reason:
                    self._json(403, {"error": reason, "locked": True})
                    return True
        return False

    def _raw(self, fn, query: str):
        from urllib.parse import parse_qs
        # An early answer leaves the body unread, so don't reuse this connection.
        self.close_connection = True
        if self._locked(urlsplit(self.path).path):
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if length <= 0:
            self._json(411, {"error": "Nothing was sent"})
            return
        try:
            status, obj = fn({k: v[0] for k, v in parse_qs(query).items()}, self.rfile, length)
        except Exception as e:  # report, don't crash the server
            status, obj = 500, {"error": str(e)}
        self._json(status, obj)

    def _api(self, method: str, path: str, query: str, body: bytes = b""):
        from urllib.parse import parse_qs
        fn = API.get((method, path))
        if fn is None:
            self._send(404, b"not found", "text/plain")
            return
        if self._locked(path):
            return
        try:
            data = json.loads(body) if body else {}
            q = {k: v[0] for k, v in parse_qs(query).items()}
            status, obj = fn(q, data)
        except Exception as e:  # report, don't crash the server
            status, obj = 500, {"error": str(e)}
        self._json(status, obj)


RESTART = [False]  # set by an update: main() starts MC Helper again after the server stops


@raw_api("POST", "/api/self-update")
def post_self_update(query, stream, length):
    """A new mc-helper.zip as the body: copy its files in, then restart."""
    import tempfile
    import updater
    import game
    import tasks
    if game.STATE.get("busy") or game.STATE.get("running") or tasks.TASK.get("active"):
        return 409, {"error": "Wait for Minecraft / downloads to finish, then update"}
    fd, tmp = tempfile.mkstemp(suffix=".zip")
    try:
        with os.fdopen(fd, "wb") as out:
            left = length
            while left > 0:
                chunk = stream.read(min(left, 1 << 20))
                if not chunk:
                    return 400, {"error": "The upload stopped part-way — try again"}
                out.write(chunk)
                left -= len(chunk)
        try:
            count = updater.apply(Path(tmp), config.ROOT)
        except (ValueError, zipfile.BadZipFile) as e:
            return 400, {"error": str(e) if not isinstance(e, zipfile.BadZipFile) else "That isn't a zip file"}
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass
    logbuf.add("helper", f"Updated MC Helper ({count} files) — restarting")
    if RESTART_HOOK:
        RESTART_HOOK[0]()
    return 200, {"updated": count, "restarting": bool(RESTART_HOOK)}


def _busy() -> bool:
    import game
    import tasks
    return bool(game.STATE.get("busy") or game.STATE.get("running") or tasks.TASK.get("active"))


@api("POST", "/api/update/check")
def post_update_check(query, body):
    import github_update
    try:
        return 200, github_update.check()
    except ValueError as e:
        return 400, {"error": str(e)}


@api("POST", "/api/update/github")
def post_update_github(query, body):
    """Update from the GitHub repository, then restart."""
    import github_update
    if _busy():
        return 409, {"error": "Wait for Minecraft / downloads to finish, then update"}
    try:
        r = github_update.download_and_apply(config.ROOT)
    except (ValueError, zipfile.BadZipFile) as e:
        return 400, {"error": str(e) if not isinstance(e, zipfile.BadZipFile) else "GitHub sent something that isn't a zip"}
    logbuf.add("helper", f"Updated MC Helper from GitHub to {r['version']} ({r['updated']} files) — restarting")
    if RESTART_HOOK:
        RESTART_HOOK[0]()
    return 200, dict(r, restarting=bool(RESTART_HOOK))


@api("POST", "/api/update/token")
def post_update_token(query, body):
    """Save (or clear) the read-only GitHub token, only in this PC's config.json."""
    cfg = config.load_config()
    token = str(body.get("token") or "").strip()
    if token and (len(token) > 300 or any(c.isspace() for c in token)):
        return 400, {"error": "That doesn't look like a GitHub token"}
    cfg["github_token"] = token or None
    config.save_config(cfg)
    return 200, {"has_token": bool(token)}


RESTART_HOOK: list = []


def make_server(port: int = config.PORT, relay_obj: Optional[relay.Relay] = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"relay_obj": relay_obj or relay.RELAY})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    return srv


def main() -> None:
    logbuf.configure(config.ROOT / "logs" / "mc-helper.log")
    try:
        relay.set_parallel(int(config.load_config().get("parallel") or relay.DEFAULT_PARALLEL))
        relay.RELAY.direct = bool(config.load_config().get("direct"))
    except (ValueError, TypeError):
        pass
    logbuf.add("helper", "MC Helper started")
    import packs
    import packs_api  # noqa: F401  registers API routes
    import game  # noqa: F401  registers API routes
    import mods_api  # noqa: F401  registers API routes
    import details_api  # noqa: F401  registers API routes
    import worlds_api  # noqa: F401  registers API routes
    import extras_api  # noqa: F401  registers API routes
    import elsewhere_api  # noqa: F401  registers API routes
    import access_api  # noqa: F401  registers the access-key lock
    try:
        mods_api.restore_queue()  # downloads that were queued when MC Helper last stopped
    except Exception as e:  # noqa: BLE001  never stop MC Helper starting over this
        logbuf.add("helper", f"Couldn't put back the download queue: {e}", "error")
    try:
        migrated = packs.migrate_legacy(config.GAME_DIR)
    except OSError as e:
        print(e)
        migrated = packs.LEGACY_FOLDER
    if migrated:
        packs_api.select(migrated)
        print(f"Moved your existing mods and worlds into the modpack '{migrated}'.")
    try:
        srv = make_server()
    except OSError:
        print(f"Port {config.PORT} is busy — is MC Helper already running? Close the other window and try again.")
        input("Press Enter to exit.")
        return
    url = f"http://localhost:{config.PORT}"
    print(f"MC Helper running. Open {url} in Firefox (with the MC Helper extension loaded).")
    print("Keep this window open while you play. Close it to stop.")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.5, lambda: _open_firefox(url)).start()
    def restart_soon():
        RESTART[0] = True
        # Let the page get its answer first, then stop serving; main() carries on below.
        threading.Timer(0.5, srv.shutdown).start()
    RESTART_HOOK.append(restart_soon)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    if RESTART[0]:
        srv.server_close()
        args = [sys.executable, str(APP_DIR / "server.py"), "--no-browser"]
        print("Restarting MC Helper with the update…")
        if os.name == "nt":  # (os.execv on Windows mangles paths with spaces)
            import subprocess
            sys.exit(subprocess.call(args))
        os.execv(sys.executable, args)


def _open_firefox(url: str) -> None:
    try:
        webbrowser.get("firefox").open(url)
    except webbrowser.Error:
        import os
        for exe in (r"C:\Program Files\Mozilla Firefox\firefox.exe",
                    r"C:\Program Files (x86)\Mozilla Firefox\firefox.exe"):
            if os.path.exists(exe):
                import subprocess
                subprocess.Popen([exe, url])
                return
        webbrowser.open(url)


if __name__ == "__main__":
    # Run the importable `server` module, not this `__main__` copy, so routes that
    # game.py / mods_api.py register (via `from server import api`) are the ones served.
    import server
    server.main()
