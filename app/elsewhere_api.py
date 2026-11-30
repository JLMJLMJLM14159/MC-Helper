"""Page-facing API for 'Download elsewhere' (curl list) and giving files back (inbox)."""
import os

import config
import elsewhere
import mods
import mods_api
import packs_api
import relay
import store
from server import api

PLAN_DIR = config.ROOT / "download-elsewhere"
INBOX = config.ROOT / "inbox"


@api("GET", "/api/elsewhere")
def get_elsewhere(query, body):
    return 200, dict(elsewhere.status(PLAN_DIR), inbox=str(INBOX), list_dir=str(PLAN_DIR))


@api("GET", "/api/elsewhere/list")
def get_list(query, body):
    return 200, {"text": elsewhere.list_text(PLAN_DIR)}


@api("POST", "/api/elsewhere/play")
def post_plan_play(query, body):
    import game
    sel = packs_api.selected()
    if sel is None:
        return 400, {"error": packs_api.NO_PACK}
    _folder, pack, work_dir = sel

    def work(progress):
        progress(f"Listing the files {pack['name']} needs…", 0, 1)
        version = game.make_version(pack, work_dir)
        with relay.collecting() as entries:
            try:
                version.install()
            except relay.Collected:
                pass
        elsewhere.save_plan(PLAN_DIR, f"Play {pack['name']}", entries)
        progress(f"Listed {len(entries)} files", 1, 1)
    return mods_api._background("Making the download list…", work)


@api("POST", "/api/elsewhere/modpack")
def post_plan_modpack(query, body):
    import mrpack
    project_id = str(body.get("project_id", ""))

    def work(progress):
        version = mrpack._pick_version(project_id)
        f = mods._primary_file(version)
        parsed = mrpack.parse(mrpack._get(f["url"]))
        try:
            title = mods._api("GET", f"/project/{project_id}").get("title") or parsed["index"].get("name")
        except mods.ModError:
            title = parsed["index"].get("name") or "modpack"
        entries = [{"url": (x.get("downloads") or [""])[0], "sha1": (x.get("hashes") or {}).get("sha1"),
                    "size": x.get("fileSize"), "name": os.path.basename(x["path"])}
                   for x in parsed["files"] if not store.has((x.get("hashes") or {}).get("sha1"))]
        elsewhere.save_plan(PLAN_DIR, f"Modpack {title}", entries)
        progress(f"Listed {len(entries)} files", 1, 1)
    return mods_api._background("Making the download list…", work)


@api("POST", "/api/elsewhere/import")
def post_import(query, body):
    r = store.import_inbox(INBOX)
    return 200, dict(r, status=elsewhere.status(PLAN_DIR))


@api("POST", "/api/elsewhere/open")
def post_open(query, body):
    which = body.get("which")
    folder = {"inbox": INBOX, "list": PLAN_DIR}.get(which)
    if folder is None:
        return 400, {"error": "That folder can't be opened"}
    folder.mkdir(parents=True, exist_ok=True)
    mods_api.OPEN_FOLDER(folder)
    return 200, {"ok": True}
