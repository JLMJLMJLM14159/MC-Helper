"""One content download task at a time (mod/pack installs, updates), with progress the
page polls through /api/state."""
import threading
from typing import Optional

_lock = threading.Lock()
TASK = {"active": False, "label": "", "done": 0, "total": 0, "error": None}


def start(label: str, total: int = 1) -> bool:
    """Begin a task; False if another one is still running."""
    with _lock:
        if TASK["active"]:
            return False
        TASK.update(active=True, label=label, done=0, total=max(total, 1), error=None)
        return True


def step(label: str, done: int, total: int) -> None:
    with _lock:
        TASK.update(label=label, done=done, total=max(total, 1))


def finish(error: Optional[str] = None) -> None:
    with _lock:
        TASK.update(active=False, error=error)


def snapshot() -> dict:
    with _lock:
        return dict(TASK)
