"""Page-facing API routes for mods."""
import threading

import mods
import packs_api
from server import api

_lock = threading.Lock()  # one mod operation at a time


def _pack():
    """(mods_dir, {"mc_version", "loader"}) for the selected pack."""
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    _folder, pack, work_dir = sel
    return work_dir / "mods", {"mc_version": pack["mc_version"], "loader": pack["loader"]}


def _guarded(fn):
    def wrapper(query, body):
        with _lock:
            try:
                return 200, fn(query, body)
            except (mods.ModError, ValueError) as e:
                return 400, {"error": str(e)}
            except PermissionError:
                return 400, {"error": "A mod file is in use — close Minecraft first"}
    return wrapper


@api("GET", "/api/mods")
@_guarded
def get_mods(query, body):
    mods_dir, p = _pack()
    return {"mods": mods.list_mods(mods_dir, **p)}


@api("GET", "/api/search")
@_guarded
def get_search(query, body):
    q = (query.get("q") or "").strip()
    if not q:
        return {"results": []}
    mods_dir, p = _pack()
    results = mods.search(q, **p)
    installed = mods._installed_project_ids(mods_dir)
    for r in results:
        r["installed"] = r["project_id"] in installed
    return {"results": results}


@api("POST", "/api/install")
@_guarded
def post_install(query, body):
    mods_dir, p = _pack()
    return {"added": mods.install(mods_dir, str(body.get("project_id", "")), **p)}


@api("POST", "/api/remove")
@_guarded
def post_remove(query, body):
    mods_dir, _p = _pack()
    mods.remove(mods_dir, str(body.get("file", "")))
    return {"ok": True}


@api("POST", "/api/update-all")
@_guarded
def post_update_all(query, body):
    mods_dir, p = _pack()
    return {"updated": mods.update_all(mods_dir, **p)}
