"""The multiplayer server list (servers.dat, NBT) of a pack. Unknown fields are kept."""
import os
import re
from pathlib import Path
from typing import List

import nbt
import packs


def _path(game_dir: Path, folder: str) -> Path:
    return packs.pack_dir(game_dir, folder) / "servers.dat"


def _load(game_dir: Path, folder: str) -> nbt.Compound:
    p = _path(game_dir, folder)
    if not p.is_file():
        return nbt.Compound({"servers": nbt.List(nbt.COMPOUND, [])})
    root = nbt.loads(p.read_bytes())
    if "servers" not in root.value:
        root.value["servers"] = nbt.List(nbt.COMPOUND, [])
    return root


def _save(game_dir: Path, folder: str, root: nbt.Compound) -> None:
    p = _path(game_dir, folder)
    part = p.with_name(p.name + ".part")
    part.write_bytes(nbt.dumps(root))
    os.replace(part, p)


def _check(name: str, ip: str) -> None:
    if not name or len(name) > 100:
        raise ValueError("Give the server a name (up to 100 characters)")
    if not ip or len(ip) > 255 or not re.fullmatch(r"[A-Za-z0-9.\-_:\[\]]+", ip):
        raise ValueError("The server address looks wrong (e.g. play.example.net or 1.2.3.4:25565)")


def _str(c: nbt.Compound, key: str) -> str:
    t = c.value.get(key)
    return t.value if isinstance(t, nbt.String) else ""


def list_servers(game_dir: Path, folder: str) -> List[dict]:
    items = _load(game_dir, folder).value["servers"].value
    return [{"index": i, "name": _str(c, "name"), "ip": _str(c, "ip")} for i, c in enumerate(items)]


def _items(root: nbt.Compound) -> list:
    lst = root.value["servers"]
    lst.elem_type = nbt.COMPOUND
    return lst.value


def _index(items: list, index: int) -> int:
    if not isinstance(index, int) or not 0 <= index < len(items):
        raise ValueError("That server isn't in the list")
    return index


def add(game_dir: Path, folder: str, name: str, ip: str) -> None:
    _check(name, ip)
    root = _load(game_dir, folder)
    _items(root).append(nbt.Compound({"name": nbt.String(name), "ip": nbt.String(ip)}))
    _save(game_dir, folder, root)


def update(game_dir: Path, folder: str, index: int, name: str, ip: str) -> None:
    _check(name, ip)
    root = _load(game_dir, folder)
    items = _items(root)
    c = items[_index(items, index)]
    c.value["name"], c.value["ip"] = nbt.String(name), nbt.String(ip)
    _save(game_dir, folder, root)


def remove(game_dir: Path, folder: str, index: int) -> None:
    root = _load(game_dir, folder)
    items = _items(root)
    del items[_index(items, index)]
    _save(game_dir, folder, root)


def move(game_dir: Path, folder: str, index: int, delta: int) -> None:
    root = _load(game_dir, folder)
    items = _items(root)
    i = _index(items, index)
    j = max(0, min(len(items) - 1, i + delta))
    items.insert(j, items.pop(i))
    _save(game_dir, folder, root)
