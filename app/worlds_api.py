"""Page-facing API for the worlds manager."""
import game
import mods_api
import packs_api
import worlds
from server import api


def _folder():
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    return sel[0]


def _not_playing():
    if game.STATE.get("busy"):
        raise ValueError("Close Minecraft first")


def _ok(fn):
    def wrapper(query, body):
        try:
            return 200, fn(query, body)
        except ValueError as e:
            return 400, {"error": str(e)}
    return wrapper


@api("GET", "/api/worlds")
@_ok
def get_worlds(query, body):
    f = _folder()
    return {"worlds": worlds.list_worlds(packs_api.GAME_DIR, f), "backups": worlds.list_backups(packs_api.GAME_DIR, f)}


@api("POST", "/api/worlds/backup")
def post_backup(query, body):
    try:
        f = _folder()
        _not_playing()
    except ValueError as e:
        return 400, {"error": str(e)}
    world = str(body.get("world", ""))
    return mods_api.queue_job(f"Back up {world}", "world_backup", {"folder": f, "world": world})


@mods_api.job_kind("world_backup")
def _job_world_backup(a):
    return (lambda progress: worlds.backup(packs_api.GAME_DIR, a["folder"], a["world"], progress=progress)), None, None


@api("POST", "/api/worlds/restore")
@_ok
def post_restore(query, body):
    return worlds.restore(packs_api.GAME_DIR, _folder(), str(body.get("file", "")))


@api("POST", "/api/worlds/delete")
@_ok
def post_delete_world(query, body):
    f = _folder()
    _not_playing()
    return {"moved_to": str(worlds.delete_world(packs_api.GAME_DIR, f, str(body.get("world", ""))))}
