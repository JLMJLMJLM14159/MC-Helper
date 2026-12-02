"""Remembered Modrinth answers, so the installed lists show names, icons and versions at
once instead of asking Modrinth (through Firefox) every time.

- versions: a file's SHA-1 -> its Modrinth version. A given file is always the same
  version, so this never goes stale ("not on Modrinth" is re-checked after a day).
- projects: name and icon of a project (refreshed after a week).
- files: a file's SHA-1 by path, size and modified time, so jars aren't re-read.
Kept in game/mod-info.json, shared by every modpack."""
import json
import os
import threading
import time
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

NEGATIVE_SECONDS = 24 * 3600
PROJECT_SECONDS = 7 * 24 * 3600
KEEP_VERSION_FIELDS = ("id", "project_id", "name", "version_number", "dependencies", "files", "loaders",
                       "game_versions", "version_type", "date_published")

_lock = threading.RLock()
_path: list = [None]
_data: list = [None]


def configure(path: Optional[Path]) -> None:
    with _lock:
        _path[0] = Path(path) if path else None
        _data[0] = None


def clear() -> None:
    with _lock:
        _data[0] = {"versions": {}, "projects": {}, "files": {}, "nested": {}}
        _save()


def _file() -> Path:
    if _path[0] is None:
        import config
        _path[0] = config.GAME_DIR / "mod-info.json"
    return _path[0]


def _load() -> dict:
    if _data[0] is None:
        try:
            d = json.loads(_file().read_text(encoding="utf-8"))
            if not isinstance(d, dict):
                raise ValueError
        except (OSError, ValueError):
            d = {}
        _data[0] = {k: dict(d.get(k) or {}) for k in ("versions", "projects", "files", "nested")}
    return _data[0]


def _save() -> None:
    try:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".part")
        tmp.write_text(json.dumps(_data[0]), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass  # only a speed-up


# -- file fingerprints ----------------------------------------------------

def file_sha1(path: Path, compute) -> str:
    try:
        st = path.stat()
    except OSError:
        return compute(path)
    key = str(path.resolve())
    with _lock:
        hit = _load()["files"].get(key)
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime_ns:
            return hit[2]
    sha = compute(path)
    with _lock:
        _load()["files"][key] = [st.st_size, st.st_mtime_ns, sha]
        _save()
    return sha


# -- versions by file SHA-1 ------------------------------------------------

def versions(hashes: Iterable[str]) -> Tuple[Dict[str, dict], list]:
    """(known versions, hashes still to ask Modrinth about)."""
    now = time.time()
    known, missing = {}, []
    with _lock:
        vs = _load()["versions"]
        for h in hashes:
            e = vs.get(h)
            if e and e.get("v") is not None:
                known[h] = e["v"]
            elif e and now - e.get("t", 0) < NEGATIVE_SECONDS:
                continue  # checked recently: not on Modrinth
            else:
                missing.append(h)
    return known, missing


def put_versions(asked: Iterable[str], found: Dict[str, dict]) -> None:
    now = time.time()
    with _lock:
        vs = _load()["versions"]
        new = False
        for h in asked:
            v = found.get(h)
            kept = {k: v[k] for k in KEEP_VERSION_FIELDS if k in v} if v else None
            new = new or (vs.get(h) or {}).get("v") != kept
            vs[h] = {"v": kept, "t": now}
        _save()
    if new:
        import changes
        changes.note("content")


# -- projects ---------------------------------------------------------------

def projects(pids: Iterable[str], fresh_only: bool = True) -> Tuple[Dict[str, dict], list]:
    now = time.time()
    known, missing = {}, []
    with _lock:
        ps = _load()["projects"]
        for pid in pids:
            e = ps.get(pid)
            if e and (not fresh_only or now - e.get("t", 0) < PROJECT_SECONDS):
                known[pid] = e["p"]
            else:
                missing.append(pid)
    return known, missing


def put_projects(found: Iterable[dict]) -> None:
    now = time.time()
    with _lock:
        ps = _load()["projects"]
        new = False
        for p in found:
            kept = {"id": p["id"], "title": p.get("title"), "icon_url": p.get("icon_url"), "loaders": p.get("loaders")}
            new = new or (ps.get(p["id"]) or {}).get("p") != kept
            ps[p["id"]] = {"p": kept, "t": now}
        _save()
    if new:
        import changes
        changes.note("content")


# -- mods carried inside other mods (jar-in-jar) -------------------------------

def nested(sha: str):
    with _lock:
        return _load()["nested"].get(sha)


def put_nested(sha: str, hashes) -> None:
    with _lock:
        _load()["nested"][sha] = list(hashes)
        _save()
