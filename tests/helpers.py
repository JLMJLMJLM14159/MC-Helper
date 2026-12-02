"""Test helpers: put app/ on sys.path and provide a fake extension worker."""
import sys
import threading
from pathlib import Path

APP = Path(__file__).resolve().parent.parent / "app"
if str(APP) not in sys.path:
    sys.path.insert(0, str(APP))

import relay  # noqa: E402

relay.install_into_portablemc()

import tempfile  # noqa: E402
import history  # noqa: E402
history.configure(Path(tempfile.mkdtemp()) / "downloads.json")  # tests never touch the real log folder
import infocache  # noqa: E402
infocache.configure(Path(tempfile.mkdtemp()) / "mod-info.json")
import iconcache  # noqa: E402
iconcache.configure(Path(tempfile.mkdtemp()) / "icon-cache")


class FakeWorker:
    """Plays the Firefox extension: answers relay jobs from a routes dict.

    routes: url -> (status, body_bytes) or url -> Exception message (str) to fail the job.
    """

    def __init__(self, routes, relay_obj=None):
        self.routes = routes
        self.relay = relay_obj or relay.RELAY
        self.seen = []
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def __enter__(self):
        self.relay.heartbeat()
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(2)

    def _run(self):
        while not self._stop.is_set():
            job = self.relay.next_job(0.1)
            if job is None:
                continue
            self.seen.append(job)
            route = self.routes.get(job["url"])
            if route is None:
                self.relay.complete(job["id"], 404, {}, b"not found")
            elif isinstance(route, str):
                self.relay.fail(job["id"], route)
            else:
                status, body = route
                self.relay.complete(job["id"], status, {"content-type": "application/json"}, body)


def metered(submit):
    """Wrap a fake submit so downloads count on the meter, as the real relay's do."""
    def wrapped(method, url, headers, body, timeout=120, meter=None):
        status, h, data = submit(method, url, headers, body, timeout=timeout, meter=meter)
        if meter is not None:
            meter.finish(url, len(data))
        return status, h, data
    return wrapped


def reset_queue():
    """An empty, unpaused download queue with nothing running (between tests)."""
    import mods_api
    import tasks
    with mods_api._qlock:
        mods_api.QUEUE.clear()
        mods_api.FAILED.clear()
        mods_api.PAUSE["reason"] = None
        mods_api._running[0] = None
    tasks.finish()
    relay.RELAY.reset_cancel()
