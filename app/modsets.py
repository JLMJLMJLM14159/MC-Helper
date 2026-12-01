"""Mod sets: named on/off arrangements of a pack's mods (e.g. "Performance", "Shaders").

A set remembers which mods were turned off. Applying it turns exactly those off and
everything else on; mods added after the set was saved stay on."""
from pathlib import Path
from typing import List

import mods
import packs

MAX_SETS = 30


def _base(name: str) -> str:
    return name[:-len(mods.DISABLED)] if name.endswith(mods.DISABLED) else name


def _sets(pack_dir: Path) -> dict:
    return dict((packs._read(pack_dir) or {}).get("mod_sets") or {})


def list_sets(pack_dir: Path) -> dict:
    sets = _sets(pack_dir)
    current = {_base(p.name) for p in mods._jars(pack_dir / "mods", include_disabled=True) if p.name.endswith(mods.DISABLED)}
    active = next((n for n, off in sets.items() if set(off) == current), None)
    return {"sets": sorted(sets, key=str.lower), "active": active}


def save(pack_dir: Path, name: str) -> dict:
    name = str(name or "").strip()
    if not name or len(name) > 40:
        raise ValueError("Give the mod set a name (up to 40 characters)")
    data = packs._read(pack_dir) or {}
    sets = dict(data.get("mod_sets") or {})
    if name not in sets and len(sets) >= MAX_SETS:
        raise ValueError(f"Up to {MAX_SETS} mod sets per modpack")
    sets[name] = sorted(_base(p.name) for p in mods._jars(pack_dir / "mods", include_disabled=True)
                        if p.name.endswith(mods.DISABLED))
    data["mod_sets"] = sets
    packs._write(pack_dir, data)
    return list_sets(pack_dir)


def apply(pack_dir: Path, name: str) -> List[str]:
    """Turn the set's mods off and every other mod on. Returns the files that changed."""
    sets = _sets(pack_dir)
    if name not in sets:
        raise ValueError(f"No mod set called {name!r}")
    off = set(sets[name])
    changed = []
    for p in mods._jars(pack_dir / "mods", include_disabled=True):
        is_off = p.name.endswith(mods.DISABLED)
        if is_off != (_base(p.name) in off):
            changed.append(mods.toggle(pack_dir / "mods", p.name))
    return changed


def delete(pack_dir: Path, name: str) -> dict:
    data = packs._read(pack_dir) or {}
    sets = dict(data.get("mod_sets") or {})
    if sets.pop(name, None) is None:
        raise ValueError(f"No mod set called {name!r}")
    data["mod_sets"] = sets
    packs._write(pack_dir, data)
    return list_sets(pack_dir)
