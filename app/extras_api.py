"""Page-facing API for screenshots and the multiplayer server list."""
import base64

import game
import packs_api
import servers_dat
import shots
from server import api


def _folder():
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    return sel[0]


def _ok(fn):
    def wrapper(query, body):
        try:
            return 200, fn(query, body)
        except ValueError as e:
            return 400, {"error": str(e)}
    return wrapper


@api("GET", "/api/screenshots")
@_ok
def get_shots(query, body):
    return {"shots": shots.list_shots(packs_api.GAME_DIR, _folder())}


@api("GET", "/api/screenshot")
@_ok
def get_shot(query, body):
    data = shots.get_shot(packs_api.GAME_DIR, _folder(), str(query.get("file", "")))
    return {"png_b64": base64.b64encode(data).decode("ascii")}


@api("POST", "/api/screenshots/delete")
@_ok
def post_delete_shot(query, body):
    shots.delete_shot(packs_api.GAME_DIR, _folder(), str(body.get("file", "")))
    return {"ok": True}


@api("GET", "/api/servers")
@_ok
def get_servers(query, body):
    return {"servers": servers_dat.list_servers(packs_api.GAME_DIR, _folder())}


def _editable():
    # Minecraft rewrites servers.dat itself while it runs; edits now would be lost.
    if game.STATE.get("busy"):
        raise ValueError("Close Minecraft before editing the server list")
    return _folder()


def _int(v) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        raise ValueError("That server isn't in the list")


@api("POST", "/api/servers/add")
@_ok
def post_add(query, body):
    servers_dat.add(packs_api.GAME_DIR, _editable(), str(body.get("name", "")).strip(), str(body.get("ip", "")).strip())
    return {"ok": True}


@api("POST", "/api/servers/update")
@_ok
def post_update(query, body):
    servers_dat.update(packs_api.GAME_DIR, _editable(), _int(body.get("index")),
                       str(body.get("name", "")).strip(), str(body.get("ip", "")).strip())
    return {"ok": True}


@api("POST", "/api/servers/remove")
@_ok
def post_remove(query, body):
    servers_dat.remove(packs_api.GAME_DIR, _editable(), _int(body.get("index")))
    return {"ok": True}


@api("POST", "/api/servers/move")
@_ok
def post_move(query, body):
    servers_dat.move(packs_api.GAME_DIR, _editable(), _int(body.get("index")), _int(body.get("delta")))
    return {"ok": True}
