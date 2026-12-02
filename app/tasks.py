"""One content download task at a time (mod/pack installs, updates), with progress the
page polls through /api/state. `seq` goes up with every task so the page can notice
tasks that start and finish between two polls."""
import threading
import time
from typing import Optional

import logbuf
import relay

_lock = threading.Lock()
_started = [0.0]
TASK = {"seq": 0, "active": False, "label": "", "done": 0, "total": 0, "error": None, "needs_world": None,
        "stopped": False, "retry_id": None}


def start(label: str, total: int = 1) -> bool:
    """Begin a task; False if another one is still running."""
    with _lock:
        if TASK["active"]:
            return False
        TASK.update(seq=TASK["seq"] + 1, active=True, label=label, done=0, total=max(total, 1),
                    error=None, needs_world=None, stopped=False, retry_id=None)
        _started[0] = time.time()
        relay.CONTENT_METER.begin(0)
        relay.RELAY.reset_cancel("content")
    logbuf.add("helper", f"Started: {label}")
    return True


def step(label: str, done: int, total: int) -> None:
    with _lock:
        TASK.update(label=label, done=done, total=max(total, 1))


def finish(error: Optional[str] = None, needs_world: Optional[dict] = None, stopped: bool = False) -> None:
    with _lock:
        was_active = TASK["active"]
        TASK.update(active=False, error=None if stopped else error, needs_world=needs_world, stopped=stopped)
        label = TASK["label"]
    if was_active:
        import history
        history.record(label, relay.CONTENT_METER.snapshot()["done"], time.time() - _started[0])
    if stopped:
        logbuf.add("helper", f"Stopped: {label}")
    elif error:
        logbuf.add("helper", f"Failed: {error}", "error")
    elif needs_world:
        logbuf.add("helper", "Waiting for you to pick a world for the data pack")
    else:
        logbuf.add("helper", f"Finished: {label}")


def dismiss() -> None:
    """Forget a pending 'which world?' question (cancelled, or the pack changed)."""
    with _lock:
        TASK["needs_world"] = None


def snapshot() -> dict:
    with _lock:
        snap = dict(TASK)
    snap["bytes"] = relay.CONTENT_METER.snapshot()
    return snap
