"""Files downloaded somewhere else, kept by SHA-1 fingerprint until an install needs them.

Give files back by dropping them (or a .zip of them) into the inbox folder; names don't
matter because each file is identified by its content's fingerprint."""
import hashlib
import json
import os
import shutil
import threading
import zipfile
from pathlib import Path
from typing import Optional

_lock = threading.Lock()
_dir = [None]


def configure(path: Path) -> None:
    _dir[0] = Path(path)


def _cache() -> Path:
    if _dir[0] is None:
        import config
        _dir[0] = config.GAME_DIR / "download-cache"
    _dir[0].mkdir(parents=True, exist_ok=True)
    return _dir[0]


def _names_path() -> Path:
    return _cache() / "names.json"


def _names() -> dict:
    try:
        return json.loads(_names_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_names(n: dict) -> None:
    tmp = _names_path().with_suffix(".part")
    tmp.write_text(json.dumps(n), encoding="utf-8")
    os.replace(tmp, _names_path())


def _add(data_path: Optional[Path], data: Optional[bytes], name: str, names: dict) -> bool:
    if data is None:
        h = hashlib.sha1()
        with open(data_path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
    else:
        digest = hashlib.sha1(data).hexdigest()
    target = _cache() / digest
    names.setdefault(os.path.basename(name), [])
    if digest not in names[os.path.basename(name)]:
        names[os.path.basename(name)].append(digest)
    if target.exists():
        return False
    part = target.with_suffix(".part")
    if data is None:
        shutil.copyfile(data_path, part)
    else:
        part.write_bytes(data)
    os.replace(part, target)
    return True


def import_inbox(inbox: Path) -> dict:
    """Move every file in the inbox (and inside .zip files there) into the cache."""
    added = already = 0
    inbox.mkdir(parents=True, exist_ok=True)
    with _lock:
        names = _names()
        for p in sorted(inbox.rglob("*")):
            if not p.is_file():
                continue
            if p.suffix.lower() == ".zip":
                try:
                    with zipfile.ZipFile(p) as z:
                        for info in z.infolist():
                            if info.is_dir():
                                continue
                            if _add(None, z.read(info), info.filename, names):
                                added += 1
                            else:
                                already += 1
                except zipfile.BadZipFile:
                    continue
            elif _add(p, None, p.name, names):
                added += 1
            else:
                already += 1
            p.unlink()
        _save_names(names)
        for d in sorted((x for x in inbox.rglob("*") if x.is_dir()), key=lambda x: len(x.parts), reverse=True):
            try:
                d.rmdir()
            except OSError:
                pass
    return {"added": added, "already": already}


def has(sha1: Optional[str]) -> bool:
    return bool(sha1) and (_cache() / sha1).is_file()


def by_name(name: str, size: Optional[int] = None) -> Optional[str]:
    for digest in _names().get(os.path.basename(name), []):
        p = _cache() / digest
        if p.is_file() and (size is None or p.stat().st_size == size):
            return digest
    return None


def take(sha1: Optional[str], dst: Path) -> bool:
    """Move a cached file to dst. False if it isn't cached."""
    with _lock:
        if not has(sha1):
            return False
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.replace(_cache() / sha1, dst) if _same_drive(_cache(), dst.parent) else shutil.move(str(_cache() / sha1), str(dst))
        return True


def keep(path: Path, sha1: str, alias: Optional[str] = None) -> bool:
    """Move an already-downloaded file (whose SHA-1 is `sha1`) into the cache, so the next
    try uses it instead of downloading it again. False if it wasn't kept."""
    with _lock:
        if not sha1 or not path.is_file():
            return False
        target = _cache() / sha1
        if target.exists():
            return False
        try:
            os.replace(path, target) if _same_drive(path.parent, _cache()) else shutil.move(str(path), str(target))
        except OSError:
            return False
        names = _names()
        for n in filter(None, (path.name, alias)):
            names.setdefault(n, [])
            if sha1 not in names[n]:
                names[n].append(sha1)
        _save_names(names)
        return True


def pop_bytes(sha1: Optional[str]) -> Optional[bytes]:
    with _lock:
        if not has(sha1):
            return None
        p = _cache() / sha1
        data = p.read_bytes()
        p.unlink()
        return data


def _same_drive(a: Path, b: Path) -> bool:
    try:
        return os.stat(a).st_dev == os.stat(b).st_dev
    except OSError:
        return False
