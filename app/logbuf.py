"""The helper's log: recent lines in memory for the page's Log tab, plus a file.

Sources: "helper" (downloads, sign-in, errors, extension) and "game" (Minecraft's own
output while it runs)."""
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import List, Optional

MAX_FILE_BYTES = 5 * 1024 * 1024

_lock = threading.Lock()
_lines: deque = deque(maxlen=2000)
_seq = 0
_path: Optional[Path] = None


def configure(path: Optional[Path], capacity: int = 2000) -> None:
    global _lines, _path
    with _lock:
        _lines = deque(_lines, maxlen=capacity)
        _path = path


def _write(line: str) -> None:
    if _path is None:
        return
    try:
        _path.parent.mkdir(parents=True, exist_ok=True)
        if _path.exists() and _path.stat().st_size > MAX_FILE_BYTES:
            os.replace(_path, _path.with_suffix(_path.suffix + ".1"))
        with open(_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass  # logging must never break the helper


def add(source: str, text: str, level: str = "info") -> int:
    global _seq
    now = time.time()
    with _lock:
        _seq += 1
        _lines.append({"seq": _seq, "time": now, "source": source, "level": level, "text": text})
        seq = _seq
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now))
        _write(f"{stamp} [{source}] {'ERROR ' if level == 'error' else ''}{text}")
    return seq


def since(after: int) -> List[dict]:
    with _lock:
        return [dict(l) for l in _lines if l["seq"] > after]


def clear() -> None:
    with _lock:
        _lines.clear()
