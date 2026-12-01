"""How much was downloaded through Firefox, per day (shown in the Log tab)."""
import datetime
import json
import os
import threading
from pathlib import Path
from typing import Optional

import logbuf

_lock = threading.Lock()
_path = [None]
KEEP_DAYS = 90


def configure(path: Path) -> None:
    _path[0] = Path(path)


def _file() -> Path:
    if _path[0] is None:
        import config
        _path[0] = config.ROOT / "logs" / "downloads.json"
    return _path[0]


def _load() -> dict:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def fmt(n: float) -> str:
    for unit, size in (("GB", 1 << 30), ("MB", 1 << 20), ("KB", 1 << 10)):
        if n >= size:
            return f"{n / size:.1f} {unit}"
    return f"{int(n)} B"


def record(what: str, nbytes: int, seconds: float, today: Optional[datetime.date] = None) -> None:
    if nbytes <= 0:
        return
    day = (today or datetime.date.today()).isoformat()
    with _lock:
        data = _load()
        data[day] = int(data.get(day, 0)) + int(nbytes)
        cutoff = ((today or datetime.date.today()) - datetime.timedelta(days=KEEP_DAYS)).isoformat()
        data = {d: v for d, v in data.items() if d >= cutoff}
        try:
            _file().parent.mkdir(parents=True, exist_ok=True)
            tmp = _file().with_suffix(".part")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(tmp, _file())
        except OSError:
            pass
    rate = f" ({fmt(nbytes / seconds)}/s)" if seconds >= 1 else ""
    logbuf.add("helper", f"Downloaded {fmt(nbytes)} in {_dur(seconds)}{rate} — {what}")


def _dur(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 60}m {s % 60}s" if s >= 60 else f"{s}s"


def summary(today: Optional[datetime.date] = None) -> dict:
    today = today or datetime.date.today()
    with _lock:
        data = _load()

    def since(days):
        start = (today - datetime.timedelta(days=days - 1)).isoformat()
        return sum(int(v) for d, v in data.items() if d >= start)
    days = [{"day": (today - datetime.timedelta(days=i)).isoformat(),
             "bytes": int(data.get((today - datetime.timedelta(days=i)).isoformat(), 0))} for i in range(14)]
    return {"today": since(1), "week": since(7), "month": since(30), "days": days}
