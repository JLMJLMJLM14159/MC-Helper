"""Page-facing API for 'Download elsewhere' (curl list) and giving files back (inbox)."""
import os
import threading

import config
import elsewhere
import mods
import mods_api
import packs_api
import relay
import store
from loaders import LOADER_NAMES
from server import api

PLAN_DIR = config.ROOT / "download-elsewhere"
INBOX = config.ROOT / "inbox"
RUN = lambda fn: threading.Thread(target=fn, daemon=True).start()  # noqa: E731  (replaced in tests)

# Making a list runs on its own, so it works while a download or install is going.
MAKING = {"active": False, "error": None, "seq": 0}
_lock = threading.Lock()


def _start(work):
    with _lock:
        if MAKING["active"]:
            return 409, {"error": "Already making a download list — wait for it to finish"}
        MAKING.update(active=True, error=None, seq=MAKING["seq"] + 1)

    def run():
        error = None
        try:
            work()
        except (mods.ModError, ValueError) as e:
            error = str(e)
        except Exception as e:  # noqa: BLE001  keep the page informed
            error = f"Couldn't make the list: {e}"
        with _lock:
            MAKING.update(active=False, error=error)
    RUN(run)
    return 200, {"started": True}


def _entries(files):
    """Download-list entries for Modrinth files not already given back."""
    return [{"url": f["url"], "sha1": (f.get("hashes") or {}).get("sha1"), "size": f.get("size"),
             "name": f.get("filename") or os.path.basename(f["url"])}
            for f in files if not store.has((f.get("hashes") or {}).get("sha1"))]


@api("GET", "/api/elsewhere")
def get_elsewhere(query, body):
    with _lock:
        making = dict(MAKING)
    return 200, dict(elsewhere.status(PLAN_DIR), inbox=str(INBOX), list_dir=str(PLAN_DIR), making=making)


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

    def work():
        version = game.make_version(pack, work_dir)
        with relay.collecting() as entries:
            try:
                version.install()
            except relay.Collected:
                pass
        loader = pack["loader"]
        what = f"Minecraft {pack['mc_version']}" + ("" if loader == "vanilla" else f" with {LOADER_NAMES.get(loader, loader)} {pack.get('loader_version') or ''}".rstrip())
        elsewhere.save_plan(PLAN_DIR, f"Game files for {pack['name']}", entries,
                            f"{what}: the game, its libraries, sounds and textures, and Java — only the files "
                            f"you don't have yet. Not your mods, resource packs or shaders: those have their "
                            f"own \"Elsewhere…\" button next to Install.")
    return _start(work)


@api("POST", "/api/elsewhere/modpack")
def post_plan_modpack(query, body):
    import mrpack
    project_id = str(body.get("project_id", ""))

    def work():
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
        elsewhere.save_plan(PLAN_DIR, f"Modpack {title}", entries,
                            f"Every mod and file that comes with the modpack {title} (version "
                            f"{version.get('version_number') or '?'}). Not Minecraft itself: after installing the "
                            f"modpack, use \"Game files elsewhere…\" under Play for that.")
    return _start(work)


@api("POST", "/api/elsewhere/content")
def post_plan_content(query, body):
    """A mod / resource pack / shader / data pack (with what it needs) for the selected pack."""
    sel = packs_api.selected()
    if sel is None:
        return 400, {"error": packs_api.NO_PACK}
    _folder, pack, pack_dir = sel
    kind, project_id = str(body.get("kind", "")), str(body.get("project_id", ""))
    if kind not in mods.KIND_FOLDERS:
        return 400, {"error": f"Unknown kind: {kind}"}

    def work():
        files = mods.plan_content(pack_dir, project_id, kind=kind, mc_version=pack["mc_version"], loader=pack["loader"])
        try:
            title = mods._api("GET", f"/project/{project_id}").get("title") or project_id
        except mods.ModError:
            title = project_id
        names = [f.get("filename") or "" for f in files]
        extra = f" plus {len(files) - 1} mod{'s' if len(files) > 2 else ''} it needs" if len(files) > 1 else ""
        elsewhere.save_plan(PLAN_DIR, f"{title} for {pack['name']}", _entries(files),
                            f"The {mods.KIND_NAMES[kind]} {title}{extra}, for the modpack {pack['name']} "
                            f"({', '.join(n for n in names if n)}).")
    return _start(work)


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
