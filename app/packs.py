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

LOADERS = ("fabric", "neoforge", "forge")
WINDOWS_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
LEGACY_FOLDER = "1.21.1-fabric"
LEGACY_ITEMS = ("mods", "saves", "config", "resourcepacks", "shaderpacks", "options.txt")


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
    found = [p for p in (_read(d) for d in root.iterdir() if d.is_dir()) if p]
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
    shutil.move(str(src), str(dest))
    return dest


def migrate_legacy(game_dir: Path) -> Optional[str]:
    """Move the old single-profile files (game/mods, saves, ...) into a first pack."""
    if _packs_root(game_dir).exists():
        return None
    items = [game_dir / i for i in LEGACY_ITEMS if (game_dir / i).exists()]
    if not items:
        return None
    loader_version = None
    versions = game_dir / "versions"
    if versions.is_dir():
        for v in sorted(versions.iterdir(), reverse=True):
            if v.name.startswith("fabric-1.21.1-"):
                loader_version = v.name[len("fabric-1.21.1-"):]
                break
    d = _packs_root(game_dir) / LEGACY_FOLDER
    d.mkdir(parents=True)
    for item in items:
        shutil.move(str(item), str(d / item.name))
    (d / "mods").mkdir(exist_ok=True)
    _write(d, {"name": "1.21.1 Fabric", "mc_version": "1.21.1", "loader": "fabric",
               "loader_version": loader_version,
               "created": datetime.now().isoformat(timespec="seconds")})
    return LEGACY_FOLDER
