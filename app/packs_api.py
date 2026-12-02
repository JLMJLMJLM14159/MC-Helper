"""Page-facing API for modpacks, and the 'selected pack' shared by mods and Play."""
import threading
from pathlib import Path
from typing import Optional, Tuple

import config
import loaders
import packs
import relay
import tasks
from server import api, STATE_PROVIDERS

GAME_DIR: Path = config.GAME_DIR
CONFIG_PATH: Path = config.CONFIG_FILE

NO_PACK = "Create a modpack first"
_lock = threading.Lock()


def select(folder: Optional[str], game_dir: Optional[Path] = None, config_path: Optional[Path] = None) -> None:
    cfg_path = config_path or CONFIG_PATH
    cfg = config.load_config(cfg_path)
    if cfg.get("pack") != folder:
        tasks.dismiss()  # a "which world?" question belonged to the old pack
    cfg["pack"] = folder
    config.save_config(cfg, cfg_path)


def selected(game_dir: Optional[Path] = None, config_path: Optional[Path] = None) -> Optional[Tuple[str, dict, Path]]:
    """(folder, pack, work_dir) of the selected pack; falls back to the first pack."""
    game_dir = game_dir or GAME_DIR
    cfg_path = config_path or CONFIG_PATH
    folder = config.load_config(cfg_path).get("pack")
    pack = packs.get_pack(game_dir, folder) if folder else None
    if pack is None:
        all_packs = packs.list_packs(game_dir)
        if not all_packs:
            if folder:
                select(None, game_dir, cfg_path)
            return None
        pack = all_packs[0]
        select(pack["folder"], game_dir, cfg_path)
    return pack["folder"], pack, packs.pack_dir(game_dir, pack["folder"])


def _public(pack: dict) -> dict:
    out = {k: pack.get(k) for k in ("folder", "name", "mc_version", "loader", "loader_version", "created")}
    stats = pack.get("stats") or {}
    out["last_played"] = stats.get("last_played")
    out["play_seconds"] = stats.get("play_seconds") or 0
    out["has_icon"] = (packs.pack_dir(GAME_DIR, pack["folder"]) / "icon.png").is_file() if pack.get("folder") else False
    return out


def _user_errors(fn):
    def wrapper(query, body):
        with _lock:
            try:
                return 200, fn(query, body)
            except ValueError as e:  # includes packs.PackError
                return 400, {"error": str(e)}
            except OSError as e:
                return 400, {"error": f"Couldn't change the modpack folder: {e.strerror or e}"}
    return wrapper


@api("GET", "/api/packs")
@_user_errors
def get_packs(query, body):
    sel = selected()
    return {"packs": [_public(p) for p in packs.list_packs(GAME_DIR)], "selected": sel[0] if sel else None}


def _needs_firefox(fn):
    """Routes that look things up online: say clearly when Firefox isn't connected."""
    def wrapper(query, body):
        from portablemc.http import HttpError
        if not relay.RELAY.connected():
            return 400, {"error": relay.NOT_CONNECTED_MSG}
        try:
            return 200, fn(query, body)
        except HttpError as e:
            if e.res.status == 0:
                return 400, {"error": relay.NOT_CONNECTED_MSG}
            return 400, {"error": f"Lookup failed (HTTP {e.res.status})"}
    return wrapper


@api("GET", "/api/versions")
@_needs_firefox
def get_versions(query, body):
    return {"versions": loaders.list_releases()}


@api("GET", "/api/loaders")
@_needs_firefox
def get_loaders(query, body):
    return {"loaders": loaders.available_loaders(str(query.get("mc", "")))}


@api("POST", "/api/packs")
@_user_errors
def post_create(query, body):
    mc = str(body.get("mc_version", "")).strip()
    loader = str(body.get("loader", ""))
    if loader not in loaders.LOADERS:
        raise ValueError(f"Unknown loader: {loader}")
    lv = loaders.resolve_loader_version(loader, mc)
    if not lv:
        raise ValueError(f"{loaders.LOADER_NAMES[loader]} isn't available for Minecraft {mc}")
    pack = packs.create_pack(GAME_DIR, str(body.get("name", "")), mc, loader, lv)
    select(pack["folder"])
    return {"pack": _public(pack)}


@api("POST", "/api/packs/select")
@_user_errors
def post_select(query, body):
    pack = packs.get_pack(GAME_DIR, str(body.get("folder", "")))
    if pack is None:
        raise ValueError("That modpack doesn't exist")
    select(pack["folder"])
    return {"pack": _public(pack)}


@api("POST", "/api/packs/rename")
@_user_errors
def post_rename(query, body):
    return {"pack": _public(packs.rename_pack(GAME_DIR, str(body.get("folder", "")), str(body.get("name", ""))))}


@api("POST", "/api/packs/duplicate")
@_user_errors
def post_duplicate(query, body):
    pack = packs.duplicate_pack(GAME_DIR, str(body.get("folder", "")), str(body.get("name", "")))
    select(pack["folder"])
    return {"pack": _public(pack)}


@api("POST", "/api/packs/delete")
@_user_errors
def post_delete(query, body):
    import game
    if game.STATE.get("busy"):
        raise ValueError("Close Minecraft before deleting a modpack")
    if tasks.snapshot()["active"]:
        raise ValueError("Wait for the download to finish before deleting a modpack")
    folder = str(body.get("folder", ""))
    dest = packs.delete_pack(GAME_DIR, folder)
    if config.load_config(CONFIG_PATH).get("pack") == folder:
        select(None)
    selected()  # pick another pack if there is one
    return {"moved_to": str(dest)}


@api("GET", "/api/pack-info")
@_user_errors
def get_pack_info(query, body):
    sel = selected()
    if sel is None:
        raise ValueError(NO_PACK)
    return packs.pack_info(GAME_DIR, sel[0])


@api("POST", "/api/pack-info")
@_user_errors
def post_pack_info(query, body):
    sel = selected()
    if sel is None:
        raise ValueError(NO_PACK)
    settings = body.get("settings")
    notes = body.get("notes")
    return packs.update_pack_info(GAME_DIR, sel[0], settings=settings if isinstance(settings, dict) else None,
                                  notes=str(notes) if notes is not None else None)


@api("POST", "/api/pack-icon")
@_user_errors
def post_pack_icon(query, body):
    import base64
    import binascii
    sel = selected()
    if sel is None:
        raise ValueError(NO_PACK)
    try:
        png = base64.b64decode(str(body.get("png_b64", "")), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("The icon must be a PNG image under 2 MB")
    packs.set_icon(GAME_DIR, sel[0], png)
    return {"ok": True}


@api("GET", "/api/pack-icon")
@_user_errors
def get_pack_icon(query, body):
    import base64
    png = packs.get_icon(GAME_DIR, str(query.get("folder", "")))
    return {"png_b64": base64.b64encode(png).decode("ascii") if png else None}


def _state() -> dict:
    try:
        sel = selected()
    except Exception:
        sel = None
    return {"pack": _public(sel[1]) if sel else None}


STATE_PROVIDERS.append(_state)


def _packs_print():
    import changes
    root = GAME_DIR / "packs"
    try:
        names = sorted(p.name for p in root.iterdir() if p.is_dir() and not p.name.startswith("."))
    except OSError:
        names = []
    return (config.load_config(CONFIG_PATH).get("pack"),
            tuple((n, changes.file_print(root / n / "pack.json"), changes.file_print(root / n / "icon.png")) for n in names))


def _watch():
    import changes
    changes.watch("packs", _packs_print)


_watch()
