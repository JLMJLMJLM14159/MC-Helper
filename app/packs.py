"""Modpacks: one PortableMC work directory per pack under game/packs/<folder>/.

game/                 shared PortableMC main dir (versions, libraries, assets, jvm)
  packs/<folder>/     pack.json + mods/ config/ saves/ options.txt ...
  deleted-packs/      deleted packs are moved here, never erased
"""
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Optional

LOADERS = ("fabric", "neoforge", "forge", "vanilla")
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
LEGACY_FOLDER = "1.21.1-fabric"
# Everything in game/ that belongs to PortableMC's shared main dir; anything else in
# game/ is per-game data (mods, saves, servers.dat, screenshots, map mods' data...).
MAIN_DIR_ITEMS = {"versions", "libraries", "assets", "jvm", "bin", "packs", "deleted-packs",
                  "portablemc_auth.json"}


class PackError(ValueError):
    pass


def _packs_root(game_dir: Path) -> Path:
    return game_dir / "packs"


def slugify(name: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", name.strip()).strip("-._")[:40]
    if not slug:
        slug = "pack"
    if slug.split(".")[0].upper() in WINDOWS_RESERVED:
        slug = "pack-" + slug
    return slug


def _unique_folder(game_dir: Path, name: str) -> str:
    root = _packs_root(game_dir)
    base = slugify(name)
    folder, n = base, 2
    while (root / folder).exists():
        folder, n = f"{base}-{n}", n + 1
    return folder


def _read(d: Path) -> Optional[dict]:
    try:
        data = json.loads((d / "pack.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    data["folder"] = d.name
    return data


def _write(d: Path, data: dict) -> dict:
    data = {k: v for k, v in data.items() if k != "folder"}
    tmp = d / "pack.json.part"
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, d / "pack.json")
    return dict(data, folder=d.name)


def pack_dir(game_dir: Path, folder: str) -> Path:
    root = _packs_root(game_dir)
    if not folder or folder != Path(folder).name or folder in (".", ".."):
        raise ValueError(f"Not a modpack: {folder!r}")
    d = root / folder
    if not (d / "pack.json").is_file():
        raise ValueError(f"Not a modpack: {folder!r}")
    return d


def list_packs(game_dir: Path) -> List[dict]:
    root = _packs_root(game_dir)
    if not root.is_dir():
        return []
    # Dot-folders are modpacks still being installed.
    found = [p for p in (_read(d) for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")) if p]
    return sorted(found, key=lambda p: p.get("name", "").lower())


def get_pack(game_dir: Path, folder: str) -> Optional[dict]:
    try:
        return _read(pack_dir(game_dir, folder))
    except ValueError:
        return None


def _check_name(name: str) -> str:
    name = (name or "").strip()
    if not name:
        raise PackError("Give the modpack a name")
    return name[:80]


def create_pack(game_dir: Path, name: str, mc_version: str, loader: str,
                loader_version: Optional[str]) -> dict:
    name = _check_name(name)
    if loader not in LOADERS:
        raise PackError(f"Unknown loader: {loader}")
    d = _packs_root(game_dir) / _unique_folder(game_dir, name)
    (d / "mods").mkdir(parents=True)
    return _write(d, {"name": name, "mc_version": mc_version, "loader": loader,
                      "loader_version": loader_version,
                      "created": datetime.now().isoformat(timespec="seconds")})


def rename_pack(game_dir: Path, folder: str, name: str) -> dict:
    d = pack_dir(game_dir, folder)
    data = _read(d)
    data["name"] = _check_name(name)
    return _write(d, data)


def duplicate_pack(game_dir: Path, folder: str, name: str) -> dict:
    src = pack_dir(game_dir, folder)
    old = _read(src)
    new = create_pack(game_dir, name, old["mc_version"], old["loader"], old.get("loader_version"))
    dst = pack_dir(game_dir, new["folder"])
    for sub in ("mods", "config"):
        if (src / sub).is_dir():
            shutil.copytree(src / sub, dst / sub, dirs_exist_ok=True)
    return new


def delete_pack(game_dir: Path, folder: str) -> Path:
    src = pack_dir(game_dir, folder)
    trash = game_dir / "deleted-packs"
    trash.mkdir(parents=True, exist_ok=True)
    dest = trash / f"{folder}-{datetime.now().strftime('%Y%m%d-%H%M%S')}"
    n = 2
    while dest.exists():
        dest = trash / f"{folder}-{datetime.now().strftime('%Y%m%d-%H%M%S')}-{n}"
        n += 1
    # A plain rename is all-or-nothing (same drive). shutil.move would fall back to
    # copy-then-delete when a file is locked and could leave a half-deleted pack.
    try:
        os.rename(src, dest)
    except OSError as e:
        raise PackError(f"Couldn't move the modpack: a file in it is in use ({e.strerror or e}). "
                        "Close Minecraft and any windows showing that folder, then try again.")
    return dest


def migrate_legacy(game_dir: Path) -> Optional[str]:
    """Move the old single-profile game data (game/mods, saves, servers.dat, ...) into a
    first pack. pack.json is written first and each item is moved on its own, so a failure
    partway leaves a listed pack and is finished on the next start. Never overwrites."""
    if not game_dir.is_dir():
        return None
    root = _packs_root(game_dir)
    d = root / LEGACY_FOLDER
    if root.exists() and not d.exists():
        return None  # packs already in use; nothing legacy to adopt
    items = [p for p in game_dir.iterdir() if p.name not in MAIN_DIR_ITEMS and not p.name.startswith(".")]
    if not items:
        return None
    if not (d / "pack.json").is_file():
        loader_version = None
        versions = game_dir / "versions"
        if versions.is_dir():
            for v in sorted(versions.iterdir(), reverse=True):
                if v.name.startswith("fabric-1.21.1-"):
                    loader_version = v.name[len("fabric-1.21.1-"):]
                    break
        d.mkdir(parents=True, exist_ok=True)
        _write(d, {"name": "1.21.1 Fabric", "mc_version": "1.21.1", "loader": "fabric",
                   "loader_version": loader_version,
                   "created": datetime.now().isoformat(timespec="seconds")})
    moved, errors = 0, []
    for item in items:
        dest = d / item.name
        if dest.exists():
            continue
        try:
            os.rename(item, dest)
            moved += 1
        except OSError as e:
            errors.append(f"{item.name} ({e.strerror or e})")
    (d / "mods").mkdir(exist_ok=True)
    if errors:
        raise OSError("Couldn't move into the '1.21.1 Fabric' modpack: " + ", ".join(errors)
                      + ". Close programs using them and restart MC Helper.")
    return LEGACY_FOLDER if moved else None


# ---------------------------------------------------------------------------
# Per-pack settings, notes, icon, play time
# ---------------------------------------------------------------------------

DEFAULT_SETTINGS = {"memory": None, "jvm_args": "", "width": None, "height": None}
ICON_MAX_BYTES = 2 * 1024 * 1024
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def clean_settings(new: dict, old: Optional[dict] = None) -> dict:
    out = dict(DEFAULT_SETTINGS, **(old or {}))
    if "memory" in new:
        m = new["memory"]
        if m in (None, ""):
            out["memory"] = None
        elif not (isinstance(m, str) and re.fullmatch(r"\d{1,5}[MG]", m)) or \
                (m.endswith("G") and int(m[:-1]) > 64) or (m.endswith("M") and int(m[:-1]) > 65536):
            raise PackError("Memory looks like 4G or 4096M (up to 64G)")
        else:
            out["memory"] = m
    if "jvm_args" in new:
        a = new["jvm_args"] or ""
        if not isinstance(a, str) or len(a) > 2000 or "\n" in a:
            raise PackError("Java options must be one line, under 2000 characters")
        if a.count('"') % 2:
            raise PackError("Java options have an unclosed double quote")
        out["jvm_args"] = a.strip()
    for key in ("width", "height"):
        if key in new:
            v = new[key]
            if v in (None, ""):
                out[key] = None
            else:
                try:
                    v = int(v)
                except (TypeError, ValueError):
                    raise PackError("Window size must be a number of pixels")
                if not 320 <= v <= 7680:
                    raise PackError("Window size must be between 320 and 7680 pixels")
                out[key] = v
    return out


def pack_info(game_dir: Path, folder: str) -> dict:
    d = pack_dir(game_dir, folder)
    data = _read(d)
    stats = dict({"play_seconds": 0, "last_played": None}, **(data.get("stats") or {}))
    return {"settings": dict(DEFAULT_SETTINGS, **(data.get("settings") or {})), "notes": data.get("notes") or "",
            "stats": stats, "has_icon": (d / "icon.png").is_file()}


def update_pack_info(game_dir: Path, folder: str, settings: Optional[dict] = None,
                     notes: Optional[str] = None) -> dict:
    d = pack_dir(game_dir, folder)
    data = _read(d)
    if settings is not None:
        data["settings"] = clean_settings(settings, data.get("settings"))
    if notes is not None:
        if len(notes) > 20000:
            raise PackError("Notes are too long")
        data["notes"] = notes
    _write(d, data)
    return pack_info(game_dir, folder)


def set_icon(game_dir: Path, folder: str, png: bytes) -> None:
    if not png.startswith(PNG_MAGIC) or len(png) > ICON_MAX_BYTES:
        raise PackError("The icon must be a PNG image under 2 MB")
    d = pack_dir(game_dir, folder)
    part = d / "icon.png.part"
    part.write_bytes(png)
    os.replace(part, d / "icon.png")


def get_icon(game_dir: Path, folder: str) -> Optional[bytes]:
    p = pack_dir(game_dir, folder) / "icon.png"
    return p.read_bytes() if p.is_file() else None


def add_play_time(game_dir: Path, folder: str, seconds: float) -> None:
    d = pack_dir(game_dir, folder)
    data = _read(d)
    stats = dict({"play_seconds": 0, "last_played": None}, **(data.get("stats") or {}))
    stats["play_seconds"] = int(stats["play_seconds"]) + int(seconds)
    stats["last_played"] = datetime.now().isoformat(timespec="seconds")
    data["stats"] = stats
    _write(d, data)
