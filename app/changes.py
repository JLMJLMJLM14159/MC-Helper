"""What has happened lately, so the page can update just the parts that changed.

Every change gets a number. The page asks for /api/state once a second and is told the
newest number plus the recent changes, then reloads only what changed: the installed
list, the packs, icons, the queue, accounts, worlds, screenshots. Changes come from two places:

- note("icons") etc. from code that changes something (an icon saved, the queue moved…)
- check(): at most once a second, a quick look at the folders (names, sizes, times),
  which also catches files you add or delete yourself in Explorer.
"""
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Callable, Dict, List, Optional

KEEP = 200            # how many recent changes are remembered
CHECK_EVERY = 0.8     # seconds between two looks at the folders

_lock = threading.Lock()
_seq = [0]
_log: deque = deque(maxlen=KEEP)          # (number, time, topic)
_last_check = [0.0]
_signatures: Dict[str, object] = {}
WATCHES: Dict[str, Callable[[], object]] = {}   # topic -> function giving a fingerprint


def note(*topics: str) -> None:
    """Something changed (the page reloads that part on its next look)."""
    now = time.time()
    with _lock:
        for t in topics:
            _seq[0] += 1
            _log.append((_seq[0], now, t))


def watch(topic: str, fingerprint: Callable[[], object]) -> None:
    WATCHES[topic] = fingerprint


def check() -> None:
    """Compare each watched fingerprint with the last one (at most once a second)."""
    now = time.time()
    with _lock:
        if now - _last_check[0] < CHECK_EVERY:
            return
        _last_check[0] = now
    changed = []
    for topic, fn in list(WATCHES.items()):
        try:
            sig = fn()
        except Exception:  # noqa: BLE001  a folder being written to, etc.: look again next time
            continue
        if topic in _signatures and _signatures[topic] != sig:
            changed.append(topic)
        _signatures[topic] = sig
    if changed:
        note(*changed)


def state() -> dict:
    """{"seq": newest number, "recent": [[number, topic], …]} for the page."""
    check()
    with _lock:
        return {"seq": _seq[0], "recent": [[n, t] for n, _t, t in _log]}


def reset() -> None:
    with _lock:
        _seq[0] = 0
        _log.clear()
        _signatures.clear()
        _last_check[0] = 0.0


def folder_print(*folders: Optional[Path], depth: int = 1) -> tuple:
    """Names, sizes and times of the files in some folders (and `depth` levels below)."""
    out: List[tuple] = []

    def walk(d: Path, level: int):
        try:
            with os.scandir(d) as it:
                for e in it:
                    try:
                        st = e.stat()
                    except OSError:
                        continue
                    out.append((e.path, st.st_size, st.st_mtime_ns))
                    if level < depth and e.is_dir(follow_symlinks=False):
                        walk(Path(e.path), level + 1)
        except OSError:
            out.append((str(d), None, None))
    for f in folders:
        if f is not None:
            walk(Path(f), 0)
    return tuple(sorted(out))


def file_print(path: Path) -> tuple:
    try:
        st = Path(path).stat()
        return (st.st_size, st.st_mtime_ns)
    except OSError:
        return (None, None)
