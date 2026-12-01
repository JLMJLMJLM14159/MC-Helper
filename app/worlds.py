"""Worlds in a pack: list, back up (zip), restore (never overwrites), delete (to trash)."""
import os
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import List

import nbt
import packs

SKIP = {"session.lock"}


def _saves(game_dir: Path, folder: str) -> Path:
    return packs.pack_dir(game_dir, folder) / "saves"


def _world(game_dir: Path, folder: str, world: str) -> Path:
    if not world or world != os.path.basename(world) or world in (".", "..") or "/" in world or "\\" in world:
        raise ValueError(f"Not a world: {world!r}")
    d = _saves(game_dir, folder) / world
    if not (d / "level.dat").is_file():
        raise ValueError(f"Not a world: {world!r}")
    return d


def _level_name(d: Path) -> str:
    try:
        data = nbt.loads((d / "level.dat").read_bytes())
        return data.value["Data"].value["LevelName"].value or d.name
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return d.name


def _size(d: Path) -> int:
    return sum(p.stat().st_size for p in d.rglob("*") if p.is_file())


def list_worlds(game_dir: Path, folder: str) -> List[dict]:
    saves = _saves(game_dir, folder)
    if not saves.is_dir():
        return []
    out = []
    for d in sorted(saves.iterdir(), key=lambda p: p.name.lower()):
        if d.is_dir() and (d / "level.dat").is_file():
            out.append({"folder": d.name, "name": _level_name(d), "size": _size(d),
                        "last_played": datetime.fromtimestamp((d / "level.dat").stat().st_mtime).isoformat(timespec="seconds")})
    return out


def _backup_dir(game_dir: Path, folder: str) -> Path:
    packs.pack_dir(game_dir, folder)  # validates the pack folder name
    return game_dir / "backups" / folder


def backup(game_dir: Path, folder: str, world: str, progress=None) -> dict:
    src = _world(game_dir, folder, world)
    dest_dir = _backup_dir(game_dir, folder)
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime('%Y%m%d-%H%M%S')
    name, k = f"{world}-{stamp}.zip", 2
    while (dest_dir / name).exists():  # two backups in the same second
        name = f"{world}-{stamp}{k}.zip"
        k += 1
    files = [p for p in src.rglob("*") if p.is_file() and p.name not in SKIP]
    part = dest_dir / (name + ".part")
    with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
        for i, p in enumerate(files, start=1):
            z.write(p, f"{world}/{p.relative_to(src).as_posix()}")
            if progress and (i % 50 == 0 or i == len(files)):
                progress(f"Backing up {world}…", i, len(files))
    os.replace(part, dest_dir / name)
    return {"file": name, "size": (dest_dir / name).stat().st_size}


def list_backups(game_dir: Path, folder: str) -> List[dict]:
    d = _backup_dir(game_dir, folder)
    if not d.is_dir():
        return []
    out = [{"file": p.name, "world": p.name[:-4].rsplit("-", 2)[0], "size": p.stat().st_size,
            "created": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
           for p in d.iterdir() if p.is_file() and p.suffix == ".zip"]
    return sorted(out, key=lambda b: b["created"], reverse=True)


def restore(game_dir: Path, folder: str, backup_file: str) -> dict:
    if not backup_file or backup_file != os.path.basename(backup_file) or not backup_file.endswith(".zip"):
        raise ValueError(f"Not a backup: {backup_file!r}")
    zpath = _backup_dir(game_dir, folder) / backup_file
    if not zpath.is_file():
        raise ValueError(f"Not a backup: {backup_file!r}")
    saves = _saves(game_dir, folder)
    with zipfile.ZipFile(zpath) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        tops = {PurePosixPath(n).parts[0] for n in names if PurePosixPath(n).parts}
        if len(tops) != 1:
            raise ValueError("That backup doesn't contain exactly one world")
        top = tops.pop()
        if f"{top}/level.dat" not in names:
            raise ValueError("That backup doesn't contain a Minecraft world (no level.dat)")
        for n in names:
            parts = PurePosixPath(n).parts
            if PurePosixPath(n).is_absolute() or ".." in parts or ":" in n or "\\" in n or parts[0] != top:
                raise ValueError("That backup contains an unsafe path")
        target, k = top, 1
        while (saves / target).exists():
            target = f"{top} (restored {k})"
            k += 1
        saves.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(dir=saves, prefix=".restoring-"))
        try:
            z.extractall(tmp)
            os.rename(tmp / top, saves / target)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    return {"folder": target}


def delete_world(game_dir: Path, folder: str, world: str) -> Path:
    src = _world(game_dir, folder, world)
    trash = game_dir / "deleted-worlds"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / f"{folder}-{world}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    try:
        os.rename(src, dest)
    except OSError as e:
        raise ValueError(f"Couldn't move the world: a file in it is in use ({e.strerror or e}). Close Minecraft first.")
    return dest
