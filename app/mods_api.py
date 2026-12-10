"""Page-facing API for mods, resource packs, shaders and data packs in the selected pack.

Installs and updates run in the background as one `tasks` task the page polls."""
import threading
from typing import Optional
import uuid

import mods
import relay
import packs_api
import tasks
import config
from server import api, raw_api, STATE_PROVIDERS

RUN = lambda fn: threading.Thread(target=fn, daemon=True).start()  # noqa: E731  (replaced in tests)


def _open_folder(path) -> None:
    """Show a folder in Explorer (Windows) / the file manager."""
    import os
    import subprocess
    import sys
    if sys.platform == "win32":
        os.startfile(str(path))  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


OPEN_FOLDER = _open_folder  # replaced in tests
FOLDERS_YOU_CAN_OPEN = {"new-world-datapacks", "resourcepacks", "shaderpacks", "mods", "saves", "screenshots", "config"}
_lock = threading.Lock()  # quick operations (list, remove) one at a time

BUSY = "Another download is still running"
UPLOADS = config.ROOT / "uploads"  # imported .mrpack files, deleted once installed


def _pack():
    """(pack_dir, {"mc_version", "loader"}) for the selected pack."""
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    _folder, pack, work_dir = sel
    return work_dir, {"mc_version": pack["mc_version"], "loader": pack["loader"]}


def _pack_name() -> str:
    sel = packs_api.selected()
    return sel[1]["name"] if sel else "this modpack"


def _kind(query_or_body) -> str:
    kind = str(query_or_body.get("kind") or "mod")
    if kind not in mods.KIND_FOLDERS:
        raise ValueError(f"Unknown kind: {kind}")
    return kind


def _guarded(fn):
    def wrapper(query, body):
        with _lock:
            try:
                return 200, fn(query, body)
            except (mods.ModError, ValueError) as e:
                return 400, {"error": str(e)}
            except PermissionError:
                return 400, {"error": "A file is in use — close Minecraft first"}
    return wrapper


# ---- the download queue --------------------------------------------------------
# One list. The job at the front runs; it stays in the list until it has finished, so a
# Stop (or moving another job in front of it) never loses it: it waits again, and what it
# already downloaded is kept (finished files stay; modpacks keep theirs in the cache).
_qlock = threading.RLock()
QUEUE: list = []          # [{"id", "label", "work", "project_id", "cleanup", "progress", "queued", "stop"}]
FAILED: list = []         # recent jobs that failed: [{"id", "label", "error", "spec"}] (spec: can be retried)
PAUSE = {"reason": None}  # None, "stopped" (the downloads Stop button) or "world" (a data pack needs a world)
_running: list = [None]   # the job running now (always QUEUE[0] while it runs)


# ---- jobs that survive restarts: each kind rebuilds its work from a small description ----
JOB_KINDS: dict = {}  # name -> build(args) -> (work, project_id, cleanup)


def job_kind(name: str):
    def deco(build):
        JOB_KINDS[name] = build
        return build
    return deco


def queue_job(label: str, kind: str, args: dict):
    """Queue a job that's saved to disk, so it survives updates, restarts and crashes."""
    work, project_id, cleanup = JOB_KINDS[kind](args)
    return _background(label, work, project_id, cleanup, spec={"kind": kind, "args": args})


def _pack_at(folder: str):
    """(pack_dir, {"mc_version", "loader"}) of one pack, looked up when the job runs."""
    import packs
    pack = packs.get_pack(packs_api.GAME_DIR, folder) if folder else None
    if pack is None:
        raise mods.ModError("That modpack isn't there any more")
    return packs.pack_dir(packs_api.GAME_DIR, folder), {"mc_version": pack["mc_version"], "loader": pack["loader"]}


def _selected_folder() -> str:
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    return sel[0]


def _queue_file():
    return packs_api.GAME_DIR / "queue.json"


def save_queue() -> None:
    """Write the queue to disk (after every change), so a restart or crash doesn't lose it."""
    import json
    import os
    import changes
    changes.note("queue")
    with _qlock:
        data = {"paused": PAUSE["reason"] if PAUSE["reason"] in ("stopped", "starting") else None,
                "items": [{"id": q["id"], "label": q["label"], "project_id": q.get("project_id"),
                           "progress": q.get("progress"), "spec": q["spec"]} for q in QUEUE if q.get("spec")],
                "failed": [dict(f) for f in FAILED]}
    try:
        f = _queue_file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_name(f.name + ".part")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, f)
    except OSError:
        pass


def restore_queue() -> int:
    """Put back the queue saved before MC Helper last stopped (update, restart or crash).
    A queue that was running waits for Firefox (or Direct connection), then carries on."""
    import json
    import logbuf
    try:
        data = json.loads(_queue_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return 0
    back = 0
    with _qlock:
        for saved in data.get("items") or []:
            spec = saved.get("spec") or {}
            try:
                work, project_id, cleanup = JOB_KINDS[spec["kind"]](spec.get("args") or {})
            except Exception as e:  # noqa: BLE001  a job that can't come back is skipped, not fatal
                logbuf.add("helper", f"Couldn't put back '{saved.get('label')}' in the queue: {e}", "error")
                continue
            QUEUE.append({"id": saved.get("id") or uuid.uuid4().hex[:8], "label": saved.get("label") or "Download",
                          "work": work, "project_id": project_id, "cleanup": cleanup, "progress": saved.get("progress"),
                          "queued": True, "stop": None, "spec": spec})
            back += 1
        for f in data.get("failed") or []:
            if isinstance(f, dict) and f.get("label"):
                FAILED.append({"id": f.get("id") or uuid.uuid4().hex[:8], "label": f["label"],
                               "error": f.get("error") or "", "spec": f.get("spec")})
        del FAILED[:-20]
        if back:
            PAUSE["reason"] = "stopped" if data.get("paused") == "stopped" else "starting"
    if back:
        logbuf.add("helper", f"Put back {back} download{'s' if back != 1 else ''} in the queue"
                   + (" (paused — Resume to carry on)" if PAUSE["reason"] == "stopped" else " — it carries on by itself"))
        if PAUSE["reason"] == "starting":
            threading.Thread(target=_start_when_connected, daemon=True).start()
    save_queue()
    return back


def _start_when_connected() -> None:
    import time
    while True:
        with _qlock:
            if PAUSE["reason"] != "starting" or not QUEUE:
                return
            if relay.RELAY.connected():
                PAUSE["reason"] = None
                break
        time.sleep(1)
    save_queue()
    _pump()


def _background(label: str, work, project_id=None, cleanup=None, spec=None):
    """Add `work(progress)` to the download queue (it starts at once if nothing else is
    running). Returns an API response. `cleanup()` runs if the job is removed. Jobs with a
    `spec` (see queue_job) are saved to disk."""
    item = {"id": uuid.uuid4().hex[:8], "label": label, "work": work, "project_id": project_id,
            "cleanup": cleanup, "progress": None, "queued": False, "stop": None, "spec": spec}
    with _qlock:
        if PAUSE["reason"] == "world" and _running[0] is None:
            PAUSE["reason"] = None  # this is the answer to "which world?": it goes first
            QUEUE.insert(0, item)
        elif PAUSE["reason"] == "stopped" and _running[0] is None:
            # The queue is paused, but this is something you just asked for: it runs now,
            # on its own; what was paused stays paused until Resume.
            item["solo"] = True
            QUEUE.insert(0, item)
        else:
            QUEUE.append(item)
        position = QUEUE.index(item)
        starts_now = _running[0] is None and position == 0 and (not PAUSE["reason"] or item.get("solo"))
        item["queued"] = not starts_now
    save_queue()
    _pump()
    if starts_now:
        return 200, {"started": True}
    return 200, {"queued": True, "id": item["id"], "position": position}


def _pump() -> None:
    """Start the job at the front of the queue, if nothing is running and it isn't paused."""
    with _qlock:
        if _running[0] is not None or not QUEUE or (PAUSE["reason"] and not QUEUE[0].get("solo")):
            return
        item = QUEUE[0]
        if not tasks.start(item["label"], 1):
            return
        _running[0] = item
        item["stop"] = None
        item["stopping"] = False
        tasks.TASK["needs_world"] = None
    RUN(lambda: _run(item))


def _run(item: dict) -> None:
    error = None

    def progress(lbl, done, total):
        tasks.step(lbl, done, total)
        item["progress"] = {"done": done, "total": total}
    try:
        with relay.lane("content"):  # the downloads Stop button cancels only these requests
            item["work"](progress)
    except Exception as e:  # noqa: BLE001 — a Stop shows up as whatever error the work hit
        error = e
    # Finished before the Stop could catch it: that's done, not paused.
    stopped = relay.RELAY.cancelled("content") and error is not None
    with _qlock:
        why = item.get("stop")  # "moved" (another job went in front), "removed", or None (Stop)
        if stopped:
            item["progress"] = dict(item["progress"] or {"done": 0, "total": 1},
                                    bytes=relay.CONTENT_METER.snapshot()["done"])
            if why is None:
                PAUSE["reason"] = "stopped"
        elif item in QUEUE:
            QUEUE.remove(item)
        if not QUEUE and PAUSE["reason"] == "stopped":
            PAUSE["reason"] = None  # nothing left to pause
        _running[0] = None
    if stopped:
        tasks.finish(stopped=True)
        if why == "removed" and item.get("cleanup"):
            item["cleanup"]()
    elif error is not None:
        fail_id = uuid.uuid4().hex[:8]
        tasks.TASK["retry_id"] = fail_id if item.get("spec") else None  # ready before the page sees the error
        _finish_error(error, item["project_id"])
        if tasks.TASK.get("needs_world"):
            tasks.TASK["retry_id"] = None
            with _qlock:
                PAUSE["reason"] = "world"  # wait for the world to be picked (or cancelled)
        else:
            import logbuf
            err = tasks.TASK.get("error") or str(error)
            entry = {"id": fail_id, "label": item["label"], "error": err, "spec": item.get("spec")}
            with _qlock:
                FAILED.append(entry)
                del FAILED[:-20]
            if item["queued"]:
                logbuf.add("helper", f"Queued job failed: {item['label']} — {err}", "error")
    else:
        tasks.finish()
    relay.RELAY.reset_cancel("content")
    save_queue()
    _pump()


def _interrupt(item: dict, why: Optional[str]) -> None:
    """Stop the running job; it goes back to waiting (or away, if removed)."""
    item["stop"] = why
    relay.RELAY.cancel("content")


def queue_snapshot() -> dict:
    with _qlock:
        return {"items": [{"id": q["id"], "label": q["label"], "running": q is _running[0],
                           "progress": None if q is _running[0] else q.get("progress")} for q in QUEUE],
                "paused": PAUSE["reason"],
                "stopping": bool(_running[0] is not None and _running[0].get("stopping")),
                "failed": [{"id": f.get("id"), "label": f["label"], "error": f["error"], "can_retry": bool(f.get("spec"))}
                           for f in FAILED]}


def _find(body):
    return next((q for q in QUEUE if q["id"] == body.get("id")), None)


@api("GET", "/api/queue")
def get_queue(query, body):
    return 200, queue_snapshot()


@api("POST", "/api/queue/remove")
def post_queue_remove(query, body):
    with _qlock:
        item = _find(body)
        if item is None:
            return 400, {"error": "That's no longer in the queue"}
        QUEUE.remove(item)
        running = item is _running[0]
        if running:
            _interrupt(item, "removed")  # its clean-up runs when it has stopped
        if not QUEUE and PAUSE["reason"] == "stopped":
            PAUSE["reason"] = None
    if not running and item.get("cleanup"):
        item["cleanup"]()
    save_queue()
    return 200, queue_snapshot()


@api("POST", "/api/queue/move")
def post_queue_move(query, body):
    """Move one job to position `to` (0 = the front, even in front of the running one:
    that one pauses, keeps what it downloaded, and carries on after)."""
    with _qlock:
        item = _find(body)
        if item is None:
            return 400, {"error": "That's no longer in the queue"}
        try:
            to = max(0, min(int(body.get("to", 0)), len(QUEUE) - 1))
        except (TypeError, ValueError):
            return 400, {"error": "Bad position"}
        QUEUE.remove(item)
        QUEUE.insert(to, item)
        running = _running[0]
        if running is not None and QUEUE[0] is not running:
            _interrupt(running, "moved")
    save_queue()
    return 200, queue_snapshot()


@api("POST", "/api/queue/retry")
def post_queue_retry(query, body):
    """Put a failed job back in the queue (at the end, or straight away if nothing's running)."""
    with _qlock:
        f = next((x for x in FAILED if x.get("id") == body.get("id")), None)
        if f is None:
            return 400, {"error": "That's no longer in the failed list"}
        if not f.get("spec"):
            return 400, {"error": "That one can't be retried — start it again from where you first did"}
        FAILED.remove(f)
    if tasks.TASK.get("retry_id") == f["id"]:
        tasks.TASK["retry_id"] = None
    try:
        status, obj = queue_job(f["label"], f["spec"]["kind"], f["spec"].get("args") or {})
    except Exception as e:  # noqa: BLE001  e.g. its uploaded file is gone
        save_queue()
        return 400, {"error": f"Can't retry that: {e}"}
    return status, dict(obj, queue=queue_snapshot())


@api("POST", "/api/queue/clear")
def post_queue_clear(query, body):
    with _qlock:
        dropped = list(QUEUE)
        QUEUE.clear()
        FAILED.clear()
        PAUSE["reason"] = None
        running = _running[0]
        if running is not None:
            _interrupt(running, "removed")
    for item in dropped:
        if item is not running and item.get("cleanup"):
            item["cleanup"]()
    save_queue()
    return 200, queue_snapshot()


@api("POST", "/api/queue/stop")
def post_queue_stop(query, body):
    """The downloads Stop button: pause the queue; the running job waits at the front."""
    with _qlock:
        running = _running[0]
        if running is not None:
            running["stopping"] = True
            _interrupt(running, None)
        if running is not None or QUEUE:
            PAUSE["reason"] = "stopped"  # paused straight away (the page shows "Stopping…" until it has)
    import logbuf
    logbuf.add("helper", "Stop: downloads paused")
    save_queue()
    return 200, queue_snapshot()


@api("POST", "/api/queue/resume")
def post_queue_resume(query, body):
    with _qlock:
        PAUSE["reason"] = None
    _pump()
    save_queue()
    return 200, queue_snapshot()


def _finish_error(e, project_id):
    try:
        raise e
    except mods.NeedsWorld as e:
        tasks.finish(needs_world={"project_id": project_id, "worlds": e.worlds, "again": e.again})
    except (mods.ModError, ValueError) as e:
        tasks.finish(str(e))
    except PermissionError:
        tasks.finish("A file is in use — close Minecraft first")
    except Exception as e:  # keep the page informed rather than silent
        tasks.finish(f"Something went wrong: {e}")


@api("GET", "/api/installed")
@_guarded
def get_installed(query, body):
    kind = _kind(query)
    pack_dir, p = _pack()
    import details
    import modpack_link
    if query.get("local") == "1":
        items = mods.list_local(pack_dir, kind=kind, loader=p["loader"])
    else:
        pins = details.pins(pack_dir)
        items = mods.list_installed(pack_dir, kind=kind, **p)
        for m in items:
            m["pinned"] = m.get("project_id") in pins
    for m in items:
        m["locked"] = modpack_link.is_locked(pack_dir, kind, p["loader"], m["file"])
    return {"items": items}


@api("GET", "/api/browse")
@_guarded
def get_browse(query, body):
    kind = str(query.get("kind") or "mod")
    category = str(query.get("category") or "")[:40]
    if kind == "modpack":
        res = mods.browse(query.get("q", ""), kind="modpack", mc_version="", loader="",
                          sort=query.get("sort", "downloads"), page=int(query.get("page") or 1), category=category)
        return res
    kind = _kind(query)
    pack_dir, p = _pack()
    res = mods.browse(query.get("q", ""), kind=kind, sort=query.get("sort", "downloads"),
                      page=int(query.get("page") or 1), category=category, **p)
    installed = mods.installed_project_ids(pack_dir, kind=kind, loader=p["loader"])
    for h in res["hits"]:
        h["installed"] = h["project_id"] in installed
    return res


@api("GET", "/api/categories")
@_guarded
def get_categories(query, body):
    kind = str(query.get("kind") or "mod")
    if kind != "modpack":
        kind = _kind(query)
    return {"categories": mods.categories(kind)}


@api("POST", "/api/install")
def post_install(query, body):
    try:
        kind = _kind(body)
        pack_dir, p = _pack()
    except ValueError as e:
        return 400, {"error": str(e)}
    project_id = str(body.get("project_id", ""))
    world = body.get("world")
    world = str(world) if world is not None else None
    target = body.get("target") if body.get("target") in ("new", "world") else None
    title = str(body.get("title") or "")[:80]
    label = f"Install {title} into {_pack_name()}" if title else "Starting download…"
    return queue_job(label, "install", {"folder": _selected_folder(), "kind": kind, "project_id": project_id,
                                        "world": world, "target": target})


@job_kind("install")
def _job_install(a):
    def work(progress):
        pack_dir, p = _pack_at(a["folder"])
        return mods.install_content(pack_dir, a["project_id"], kind=a["kind"], world=a.get("world"),
                                    target=a.get("target"), progress=progress, **p)
    return work, a["project_id"], None


@api("POST", "/api/remove")
@_guarded
def post_remove(query, body):
    kind = _kind(body)
    pack_dir, p = _pack()
    import modpack_link
    file = str(body.get("file", ""))
    if modpack_link.is_locked(pack_dir, kind, p["loader"], file):
        raise ValueError("This comes with the modpack — Unlink the modpack to remove it (you can still turn it off)")
    world = body.get("world")
    mods.remove_content(pack_dir, file, kind=kind, loader=p["loader"], world=str(world) if world else None)
    return {"ok": True}


@api("POST", "/api/update-all")
def post_update_all(query, body):
    try:
        kind = _kind(body)
        pack_dir, p = _pack()
    except ValueError as e:
        return 400, {"error": str(e)}
    files = body.get("files")
    only = sorted({str(f) for f in files}) if isinstance(files, list) else None
    title = str(body.get("title") or "")[:80]
    if only is not None and len(only) == 1 and title:
        label = f"Update {title} in {_pack_name()}"
    elif only is not None:
        label = f"Update {len(only)} selected in {_pack_name()}"
    else:
        label = f"Update all in {_pack_name()}"
    return queue_job(label, "update_all", {"folder": _selected_folder(), "kind": kind, "only": only})


@job_kind("update_all")
def _job_update_all(a):
    def work(progress):
        import details
        import modpack_link
        pack_dir, p = _pack_at(a["folder"])
        only = set(a["only"]) if a.get("only") is not None else None
        # Ticked items are updated even if pinned; modpack content never (it changes with the modpack).
        skip = (set() if only is not None else set(details.pins(pack_dir))) | modpack_link.locked_project_ids(pack_dir)
        return mods.update_all_content(pack_dir, kind=a["kind"], progress=progress, skip=skip, only=only, **p)
    return work, None, None


@api("POST", "/api/bulk")
@_guarded
def post_bulk(query, body):
    """Turn off / turn on / remove several ticked items at once."""
    kind = _kind(body)
    pack_dir, p = _pack()
    action = body.get("action")
    if action not in ("off", "on", "remove"):
        raise ValueError("Unknown action")
    if action in ("off", "on") and kind != "mod":
        raise ValueError("Only mods can be turned off")
    import modpack_link
    done, skipped = 0, []
    for item in body.get("items") or []:
        file, world = str(item.get("file", "")), item.get("world")
        if action == "remove":
            if not world and modpack_link.is_locked(pack_dir, kind, p["loader"], file):
                skipped.append(f"{file} (comes with the modpack)")
                continue
            mods.remove_content(pack_dir, file, kind=kind, loader=p["loader"], world=str(world) if world else None)
        else:
            off = file.endswith(mods.DISABLED)
            if off == (action == "off"):
                continue  # already that way
            mods.toggle(pack_dir / "mods", file)
        done += 1
    return {"done": done, "skipped": skipped}


@api("GET", "/api/mod-sets")
@_guarded
def get_mod_sets(query, body):
    import modsets
    return modsets.list_sets(_pack()[0])


@api("POST", "/api/mod-sets/save")
@_guarded
def post_mod_sets_save(query, body):
    import modsets
    return modsets.save(_pack()[0], str(body.get("name", "")))


@api("POST", "/api/mod-sets/apply")
@_guarded
def post_mod_sets_apply(query, body):
    import modsets
    pack_dir = _pack()[0]
    changed = modsets.apply(pack_dir, str(body.get("name", "")))
    return dict(modsets.list_sets(pack_dir), changed=len(changed))


@api("POST", "/api/mod-sets/delete")
@_guarded
def post_mod_sets_delete(query, body):
    import modsets
    return modsets.delete(_pack()[0], str(body.get("name", "")))


@api("GET", "/api/warnings")
@_guarded
def get_warnings(query, body):
    pack_dir, p = _pack()
    if p["loader"] == "vanilla":
        return {"warnings": []}
    return {"warnings": mods.warnings(pack_dir / "mods", loader=p["loader"])}


@api("POST", "/api/toggle")
@_guarded
def post_toggle(query, body):
    if _kind(body) != "mod":
        raise ValueError("Only mods can be turned off here — resource packs are switched in-game")
    pack_dir, _p = _pack()
    return {"file": mods.toggle(pack_dir / "mods", str(body.get("file", "")))}


@api("GET", "/api/shader-support")
@_guarded
def get_shader_support(query, body):
    pack_dir, p = _pack()
    return mods.shader_support(pack_dir, **p)


@api("POST", "/api/install-shader-mod")
def post_install_shader_mod(query, body):
    try:
        pack_dir, p = _pack()
        support = mods.shader_support(pack_dir, **p)
    except (ValueError, mods.ModError) as e:
        return 400, {"error": str(e)}
    if not support["mod"]:
        return 400, {"error": "No shader mod is available for this modpack's version and loader"}
    slug = support["mod"]
    return queue_job(f"Install {slug} into {_pack_name()}", "shader_mod", {"folder": _selected_folder(), "slug": slug})


@job_kind("shader_mod")
def _job_shader_mod(a):
    def work(progress):
        pack_dir, p = _pack_at(a["folder"])
        return mods.install_content(pack_dir, mods._project_id(a["slug"]) or a["slug"], kind="mod", progress=progress, **p)
    return work, None, None


@api("POST", "/api/install-modpack")
def post_install_modpack(query, body):
    import mrpack
    project_id = str(body.get("project_id", ""))
    version_id = str(body.get("version_id") or "")
    title = str(body.get("title") or "")[:80]
    return queue_job(f"Install the modpack {title}" if title else "Install a modpack", "modpack",
                     {"project_id": project_id, "version_id": version_id})


@job_kind("modpack")
def _job_modpack(a):
    def work(progress):
        import mrpack
        pack = mrpack.install_modpack(packs_api.GAME_DIR, a["project_id"], progress=progress,
                                      version_id=a.get("version_id") or "")
        packs_api.select(pack["folder"])
    return work, None, None


# ---- CurseForge (no API key): look up a pasted link, install the right file ----

@api("GET", "/api/cf/search-url")
@_guarded
def get_cf_search_url(query, body):
    import cf_search
    kind = str(query.get("kind") or "mod")
    sel = packs_api.selected()
    pack = sel[1] if sel else {}
    return {"url": cf_search.search_url(kind, str(query.get("q") or ""), pack.get("mc_version"), pack.get("loader"))}


@api("GET", "/api/cf/lookup")
@_guarded
def get_cf_lookup(query, body):
    import cf_search
    info = cf_search.lookup(str(query.get("link") or ""))
    sel = packs_api.selected()
    pack = sel[1] if sel else {}
    kind = info["kind"] or str(query.get("kind") or "mod")
    if kind != "modpack" and not pack:
        raise ValueError(packs_api.NO_PACK)
    best = cf_search.best_file(info, kind, pack.get("mc_version", ""), pack.get("loader", ""))
    others = [f for f in info["files"] if kind == "modpack"
              or cf_search.fits(f, kind, pack.get("mc_version", ""), pack.get("loader", ""))][:15]
    return dict(info, kind=kind, best=best, files=others,
                pack={"name": pack.get("name"), "mc_version": pack.get("mc_version"), "loader": pack.get("loader")})


@api("GET", "/api/mr/lookup")
@_guarded
def get_mr_lookup(query, body):
    """A pasted Modrinth link: the project (and version, if the link names one), and whether it fits."""
    import mr_link
    info = mr_link.lookup(str(query.get("link") or ""))
    sel = packs_api.selected()
    pack = sel[1] if sel else {}
    if info["kind"] != "modpack":
        if not pack:
            raise ValueError(packs_api.NO_PACK)
        pack_dir = sel[2]
        info["installed"] = info["project_id"] in mods.installed_project_ids(pack_dir, kind=info["kind"], loader=pack["loader"])
        info["fit_note"] = mr_link.fit_note(info, pack["mc_version"], pack["loader"])
        info["version_fit_note"] = mr_link.fit_note(info, pack["mc_version"], pack["loader"], of_version=True)
    info["pack"] = {"name": pack.get("name"), "mc_version": pack.get("mc_version"), "loader": pack.get("loader")}
    return info


@api("POST", "/api/cf/install")
def post_cf_install(query, body):
    kind = str(body.get("kind") or "mod")
    if kind not in mods.KIND_FOLDERS and kind != "modpack":
        return 400, {"error": f"Unknown kind: {kind}"}
    try:
        f = {"id": int(body["file_id"]), "name": str(body["name"]), "size": max(0, int(body.get("size") or 0))}
        project = int(body["project_id"])
    except (KeyError, TypeError, ValueError):
        return 400, {"error": "Look the CurseForge link up first"}
    title = str(body.get("title") or f["name"])[:80]
    if kind == "modpack":
        return queue_job(f"Install the CurseForge modpack {title}", "cf_install", {"kind": kind, "project": project, "file": f})
    try:
        folder = _selected_folder()
    except ValueError as e:
        return 400, {"error": str(e)}
    world = str(body["world"])[:200] if body.get("world") else None
    target = "world" if body.get("target") == "world" or world else None
    page = {k: body.get(k) for k in ("kind", "project_id", "file_id", "name", "size", "title")}  # to ask again with a world
    where = f"the world {world}" if world else _pack_name()
    return queue_job(f"Install {title} (CurseForge) into {where}", "cf_install",
                     {"kind": kind, "project": project, "file": f, "folder": folder, "world": world,
                      "target": target, "page": page})


@job_kind("cf_install")
def _job_cf_install(a):
    def work(progress):
        import cf_search
        import os
        name = os.path.basename(a["file"]["name"])
        if not name or name in (".", "..") or os.path.splitext(name)[1].lower() not in (".jar", ".zip"):
            raise mods.ModError(f"Refusing an odd file name from CurseForge: {name!r}")
        if a["kind"] == "datapack" and (a.get("target") == "world" or a.get("world")):
            pack_dir, _p = _pack_at(a["folder"])
            if not a.get("world"):
                again = {"path": "/api/cf/install", "body": dict(a.get("page") or {}, target="world")}
                raise mods.NeedsWorld(mods._worlds(pack_dir), again=again)
            mods._world_dir(pack_dir, a["world"])  # a real world of this pack
        if progress:
            progress(f"Downloading {name}", 0, 1)
        data = cf_search.download(a["project"], a["file"])
        if a["kind"] == "modpack":
            import curseforge
            pack = curseforge.install_any(packs_api.GAME_DIR, data, progress=progress)
            packs_api.select(pack["folder"])
            if pack.get("missing"):
                raise mods.ModError(curseforge.missing_message(pack))
            return
        pack_dir, p = _pack_at(a["folder"])
        kind = a["kind"]
        folder = pack_dir / ("mods" if kind == "mod" else mods._kind_folder(kind, p["loader"]))
        if kind == "datapack" and (a.get("target") == "world" or a.get("world")):
            folder = mods._world_dir(pack_dir, a["world"]) / "datapacks"  # (checked before downloading, below)
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        if progress:
            progress(f"Installed {name}", 1, 1)
    return work, None, None


@api("POST", "/api/open-folder")
@_guarded
def post_open_folder(query, body):
    which = str(body.get("which", ""))
    if which not in FOLDERS_YOU_CAN_OPEN and which != "pack":
        raise ValueError("That folder can't be opened")
    pack_dir, _p = _pack()
    folder = pack_dir if which == "pack" else pack_dir / which
    folder.mkdir(parents=True, exist_ok=True)
    OPEN_FOLDER(folder)
    return {"ok": True}


@api("GET", "/api/export-tree")
@_guarded
def get_export_tree(query, body):
    """What's in the modpack folder, for choosing what goes in the .mrpack."""
    import mrpack
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    return mrpack.export_tree(packs_api.GAME_DIR, sel[0])


@api("POST", "/api/export-modpack")
@_guarded
def post_export_modpack(query, body):
    import mrpack
    from datetime import datetime
    sel = packs_api.selected()
    if sel is None:
        raise ValueError(packs_api.NO_PACK)
    folder, pack, work = sel
    paths = body.get("paths")
    if paths is not None and (not isinstance(paths, list) or not all(isinstance(x, str) for x in paths) or len(paths) > 5000):
        raise ValueError("Pick the files and folders to put in the modpack")
    if paths == []:
        raise ValueError("Pick at least one file or folder to put in the modpack")
    name, version, summary = (str(body.get(k) or "") for k in ("name", "version", "summary"))
    data = mrpack.export_pack(packs_api.GAME_DIR, folder, paths=paths, name=name, version=version, summary=summary)
    if paths is not None:  # remembered for next time (like the Modrinth app)
        info = packs_api.packs._read(work) or {}
        info["export"] = {"paths": paths, "name": name.strip()[:100], "version": version.strip()[:64],
                          "summary": summary.strip()[:500]}
        packs_api.packs._write(work, info)
    out_dir = packs_api.GAME_DIR.parent / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{folder}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.mrpack"
    out.write_bytes(data)
    OPEN_FOLDER(out_dir)
    return {"path": str(out), "file": out.name}


@api("POST", "/api/import-modpack")
def post_import_modpack(query, body):
    import base64
    import binascii
    import mrpack
    try:
        data = base64.b64decode(str(body.get("mrpack_b64", "")), validate=True)
    except (binascii.Error, ValueError):
        return 400, {"error": "That isn't a valid Modrinth modpack file"}

    def work(progress):
        pack = mrpack.install_mrpack_bytes(packs_api.GAME_DIR, data, progress=progress)
        packs_api.select(pack["folder"])
    return _background("Importing the modpack…", work)


MAX_ADD_FILE = 2 * 1024 ** 3  # 2 GB: far bigger than any mod or pack


def _receive(stream, length: int, path) -> None:
    left = length
    with open(path, "wb") as out:
        while left > 0:
            chunk = stream.read(min(left, 1024 * 1024))
            if not chunk:
                raise ValueError("The upload stopped part-way — try again")
            out.write(chunk)
            left -= len(chunk)


@raw_api("POST", "/api/add-file")
def post_add_file(query, stream, length):
    """A file you picked on your PC: copied into mods, resourcepacks, shaderpacks or the data
    packs folder, whichever it is; refused (with why) if it's none of them."""
    name = str(query.get("name") or "")
    if length > MAX_ADD_FILE:
        return 400, {"error": f"{name or 'That file'} is too big to be a mod or pack"}
    UPLOADS.mkdir(parents=True, exist_ok=True)
    path = UPLOADS / f"add-{uuid.uuid4().hex[:8]}.tmp"
    try:
        _receive(stream, length, path)
        with _lock:
            pack_dir, p = _pack()
            r = mods.add_file(pack_dir, path, name, loader=p["loader"])
    except (mods.ModError, ValueError) as e:
        return 400, {"error": str(e)}
    except PermissionError:
        return 400, {"error": "A file is in use — close Minecraft first"}
    finally:
        path.unlink(missing_ok=True)
    import changes
    changes.note("content")
    return 200, dict(r, label=mods.KIND_LABELS[r["kind"]])


@raw_api("POST", "/api/import-modpack-file")
def post_import_modpack_file(query, stream, length):
    """The .mrpack file itself as the request body, saved to disk as it arrives."""
    import mrpack
    UPLOADS.mkdir(parents=True, exist_ok=True)
    path = UPLOADS / f"import-{uuid.uuid4().hex[:8]}.mrpack"
    try:
        left = length
        with open(path, "wb") as out:
            while left > 0:
                chunk = stream.read(min(left, 1024 * 1024))
                if not chunk:
                    raise ValueError("The upload stopped part-way — try again")
                out.write(chunk)
                left -= len(chunk)
    except BaseException:
        path.unlink(missing_ok=True)
        raise

    status, obj = queue_job("Import a modpack file", "import_file", {"path": str(path)})
    if status != 200:
        path.unlink(missing_ok=True)
    return status, obj


@job_kind("import_file")
def _job_import_file(a):
    from pathlib import Path
    path = Path(a["path"])
    if not path.is_file():
        raise ValueError("the uploaded file is gone")

    def work(progress):
        import curseforge
        try:
            pack = curseforge.install_any(packs_api.GAME_DIR, path, progress=progress)
        except BaseException:
            if not relay.RELAY.cancelled("content"):
                path.unlink(missing_ok=True)  # failed for good (a paused import keeps it, to carry on)
            raise
        path.unlink(missing_ok=True)
        packs_api.select(pack["folder"])
        if pack.get("missing"):  # made, but CurseForge wouldn't give some files: say which
            raise mods.ModError(curseforge.missing_message(pack))
    return work, None, lambda: path.unlink(missing_ok=True)


@api("GET", "/api/modpack-info")
@_guarded
def get_modpack_info(query, body):
    import modpack_link
    pack_dir, _p = _pack()
    link = modpack_link.info(pack_dir)
    if not link:
        return {"linked": False}
    return {"linked": True, "title": link.get("title"), "version_id": link.get("version_id"),
            "version_number": link.get("version_number"), "project_id": link.get("project_id"),
            "can_update": link["can_update"], "files": len(link.get("files") or {})}


@api("GET", "/api/modpack-versions")
@_guarded
def get_modpack_versions(query, body):
    import details
    import modpack_link
    pack_dir, _p = _pack()
    link = modpack_link.info(pack_dir)
    if not link or not link.get("project_id"):
        return {"items": []}
    return {"items": details.versions(link["project_id"])["items"]}


@api("POST", "/api/modpack/update")
def post_modpack_update(query, body):
    import modpack_link
    sel = packs_api.selected()
    if sel is None:
        return 400, {"error": packs_api.NO_PACK}
    folder = sel[0]
    version_id = str(body.get("version_id", ""))
    import game
    if game.STATE.get("busy"):
        return 400, {"error": "Close Minecraft before updating the modpack"}
    return queue_job(f"Update the modpack {_pack_name()}", "modpack_update", {"folder": folder, "version_id": version_id})


@job_kind("modpack_update")
def _job_modpack_update(a):
    def work(progress):
        import modpack_link
        return modpack_link.update(packs_api.GAME_DIR, a["folder"], a["version_id"], progress=progress)
    return work, None, None


@api("POST", "/api/modpack/unlink")
@_guarded
def post_modpack_unlink(query, body):
    import modpack_link
    pack_dir, _p = _pack()
    modpack_link.unlink(pack_dir)
    return {"ok": True}


@api("POST", "/api/task/dismiss")
def post_task_dismiss(query, body):
    tasks.dismiss()
    with _qlock:
        if PAUSE["reason"] == "world":
            PAUSE["reason"] = None
    save_queue()
    _pump()
    return 200, {"ok": True}


def _queue_state() -> dict:
    with _qlock:
        waiting = sum(1 for q in QUEUE if q is not _running[0])  # a removed job can still be winding down
        return {"count": waiting, "paused": PAUSE["reason"], "failed": len(FAILED), "running": _running[0] is not None,
                "stopping": bool(_running[0] is not None and _running[0].get("stopping"))}


STATE_PROVIDERS.append(lambda: {"task": tasks.snapshot(), "queue": _queue_state()})


def _content_print():
    """Fingerprint of the selected pack's content folders (catches files changed in Explorer too)."""
    import changes
    sel = packs_api.selected()
    if sel is None:
        return None
    folder, _pack_info, d = sel
    return (folder, changes.folder_print(d / "mods", d / "resourcepacks", d / "shaderpacks",
                                         d / "config" / "paxi" / "datapacks", d / mods.NEW_WORLD_FOLDER),
            changes.folder_print(*_world_dirs(d, "datapacks")), changes.file_print(d / "pack.json"))


def _world_dirs(d, sub: str = "") -> list:
    try:
        return [w / sub if sub else w for w in sorted((d / "saves").iterdir()) if w.is_dir()]
    except OSError:
        return []


def _worlds_print():
    import changes
    sel = packs_api.selected()
    if sel is None:
        return None
    # world names only: a world being played changes its files all the time
    return (sel[0], tuple(w.name for w in _world_dirs(sel[2])), changes.folder_print(sel[2] / "screenshots", depth=0))


def _watch():
    import changes
    changes.watch("content", _content_print)
    changes.watch("worlds", _worlds_print)


_watch()
