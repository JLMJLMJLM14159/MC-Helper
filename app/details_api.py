"""Page-facing API for the details view (project page, versions, pins)."""
import details
import mods
import mods_api
from server import api


def _ok(fn):
    def wrapper(query, body):
        try:
            return 200, fn(query, body)
        except (mods.ModError, ValueError) as e:
            return 400, {"error": str(e)}
    return wrapper


@api("GET", "/api/project")
@_ok
def get_project(query, body):
    return details.project(str(query.get("id", "")))


@api("GET", "/api/versions-of")
@_ok
def get_versions_of(query, body):
    return details.versions(str(query.get("id", "")), loader=query.get("loader") or None,
                            mc=query.get("mc") or None, channel=query.get("channel") or None,
                            page=int(query.get("page") or 1))


@api("GET", "/api/included")
@_ok
def get_included(query, body):
    return {"items": details.included(str(query.get("id", "")))}


@api("GET", "/api/dependencies")
@_ok
def get_dependencies(query, body):
    return {"items": details.dependencies(str(query.get("id", "")), loader=query.get("loader") or None,
                                          mc=query.get("mc") or None)}


@api("POST", "/api/install-version")
def post_install_version(query, body):
    try:
        kind = mods_api._kind(body)
        pack_dir, p = mods_api._pack()
    except ValueError as e:
        return 400, {"error": str(e)}
    version_id = str(body.get("version_id", ""))
    return mods_api.queue_job(f"Install a chosen version into {mods_api._pack_name()}", "install_version",
                              {"folder": mods_api._selected_folder(), "kind": kind, "version_id": version_id})


@mods_api.job_kind("install_version")
def _job_install_version(a):
    def work(progress):
        import modpack_link
        pack_dir, p = mods_api._pack_at(a["folder"])
        v = mods._api("GET", f"/version/{a['version_id']}")
        if v.get("project_id") in modpack_link.locked_project_ids(pack_dir):
            raise mods.ModError("This comes with the modpack — Unlink the modpack to pick a different version")
        return details.install_version(pack_dir, a["version_id"], kind=a["kind"], progress=progress, **p)
    return work, None, None


@api("GET", "/api/pins")
@_ok
def get_pins(query, body):
    pack_dir, _p = mods_api._pack()
    return {"pins": details.pins(pack_dir)}


@api("POST", "/api/pin")
@_ok
def post_pin(query, body):
    pack_dir, _p = mods_api._pack()
    return {"pins": details.set_pin(pack_dir, str(body.get("project_id", "")), body.get("version_id") or None)}
