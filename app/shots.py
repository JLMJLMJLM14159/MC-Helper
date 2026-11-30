"""Screenshots in a pack's screenshots/ folder."""
import os
from datetime import datetime
from pathlib import Path
from typing import List

import packs


def _dir(game_dir: Path, folder: str) -> Path:
    return packs.pack_dir(game_dir, folder) / "screenshots"


def _file(game_dir: Path, folder: str, name: str) -> Path:
    if not name or name != os.path.basename(name) or "/" in name or "\\" in name or not name.lower().endswith(".png"):
        raise ValueError(f"Not a screenshot: {name!r}")
    p = _dir(game_dir, folder) / name
    if not p.is_file():
        raise ValueError(f"Not a screenshot: {name!r}")
    return p


def list_shots(game_dir: Path, folder: str) -> List[dict]:
    d = _dir(game_dir, folder)
    if not d.is_dir():
        return []
    shots = [{"file": p.name, "size": p.stat().st_size,
              "taken": datetime.fromtimestamp(p.stat().st_mtime).isoformat(timespec="seconds")}
             for p in d.iterdir() if p.is_file() and p.suffix.lower() == ".png"]
    return sorted(shots, key=lambda s: (s["taken"], s["file"]), reverse=True)


def get_shot(game_dir: Path, folder: str, name: str) -> bytes:
    return _file(game_dir, folder, name).read_bytes()


def delete_shot(game_dir: Path, folder: str, name: str) -> None:
    _file(game_dir, folder, name).unlink()
