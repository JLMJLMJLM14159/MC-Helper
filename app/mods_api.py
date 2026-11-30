"""Page-facing API routes for mods."""
import threading

import config
import mods
from server import api

MODS_DIR = config.MODS_DIR
_lock = threading.Lock()  # one mod operation at a time


def _guarded(fn):
    def wrapper(query, body):
        with _lock:
            try:
                return 200, fn(query, body)
            except (mods.ModError, ValueError) as e:
                return 400, {"error": str(e)}
    return wrapper


@api("GET", "/api/mods")
@_guarded
def get_mods(query, body):
    return {"mods": mods.list_mods(MODS_DIR)}


@api("GET", "/api/search")
@_guarded
def get_search(query, body):
    q = (query.get("q") or "").strip()
    if not q:
        return {"results": []}
    results = mods.search(q)
    installed = mods._installed_project_ids(MODS_DIR)
    for r in results:
        r["installed"] = r["project_id"] in installed
    return {"results": results}


@api("POST", "/api/install")
@_guarded
def post_install(query, body):
    return {"added": mods.install(MODS_DIR, str(body.get("project_id", "")))}


@api("POST", "/api/remove")
@_guarded
def post_remove(query, body):
    mods.remove(MODS_DIR, str(body.get("file", "")))
    return {"ok": True}


@api("POST", "/api/update-all")
@_guarded
def post_update_all(query, body):
    return {"updated": mods.update_all(MODS_DIR)}
