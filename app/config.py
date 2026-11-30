"""Fixed settings and the small user config file."""
import json
from pathlib import Path
from typing import Optional

MC_VERSION = "1.21.1"
PORT = 7878
APP_DIR = Path(__file__).resolve().parent
ROOT = APP_DIR.parent
GAME_DIR = ROOT / "game"
MODS_DIR = GAME_DIR / "mods"
CONFIG_FILE = ROOT / "config.json"

DEFAULTS = {"memory": "4G", "email": None}


def load_config(path: Optional[Path] = None) -> dict:
    path = path or CONFIG_FILE
    data = dict(DEFAULTS)
    try:
        data.update(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return data


def save_config(data: dict, path: Optional[Path] = None) -> None:
    path = path or CONFIG_FILE
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
