"""Modrinth project pages: details, versions list (filters, changelogs), included mods,
installing a specific version, and pinned versions per pack."""
import json
import math
from pathlib import Path
from typing import Dict, List, Optional

import mods
import packs

PAGE_SIZE = 20
PROJECT_FIELDS = ("id", "slug", "title", "description", "body", "project_type", "downloads", "followers",
                  "updated", "published", "icon_url", "gallery", "categories", "loaders", "game_versions",
                  "source_url", "issues_url", "wiki_url", "discord_url", "license", "client_side", "server_side")


def project(project_id: str) -> dict:
    p = mods._api("GET", f"/project/{project_id}")
    out = {k: p.get(k) for k in PROJECT_FIELDS}
    try:
        members = mods._api("GET", f"/project/{project_id}/members")
        out["members"] = [{"username": m["user"]["username"], "role": m.get("role")} for m in members]
    except mods.ModError:
        out["members"] = []
    return out


def _version_summary(v: dict) -> dict:
    f = mods._primary_file(v) if v.get("files") else {}
    return {"id": v["id"], "project_id": v.get("project_id"), "name": v.get("name"),
            "version_number": v.get("version_number"), "version_type": v.get("version_type", "release"),
            "game_versions": v.get("game_versions", []), "loaders": v.get("loaders", []),
            "date_published": v.get("date_published"), "downloads": v.get("downloads", 0),
            "changelog": v.get("changelog") or "", "filename": f.get("filename"), "size": f.get("size"),
            "dependencies": v.get("dependencies", [])}


def versions(project_id: str, *, loader: Optional[str] = None, mc: Optional[str] = None,
             channel: Optional[str] = None, page: int = 1) -> dict:
    """All versions, newest first, filtered like modrinth.com's Versions tab."""
    vs = mods._api("GET", f"/project/{project_id}/version")
    if loader:
        vs = [v for v in vs if loader in v.get("loaders", [])]
    if mc:
        vs = [v for v in vs if mc in v.get("game_versions", [])]
    if channel:
        vs = [v for v in vs if v.get("version_type", "release") == channel]
    page = max(1, int(page))
    total = len(vs)
    items = [_version_summary(v) for v in vs[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]]
    return {"items": items, "total": total, "page": page, "pages": max(1, math.ceil(total / PAGE_SIZE))}


def included(project_id: str) -> List[dict]:
    """Mods bundled in a modpack's newest version (Modrinth lists them as embedded)."""
    vs = mods._api("GET", f"/project/{project_id}/version")
    if not vs:
        return []
    ids = sorted({d["project_id"] for d in vs[0].get("dependencies", []) if d.get("project_id")})
    if not ids:
        return []
    projects = mods._api("GET", "/projects", {"ids": json.dumps(ids)})
    return sorted(({"id": p["id"], "title": p["title"], "description": p.get("description", ""),
                    "icon_url": p.get("icon_url")} for p in projects), key=lambda p: p["title"].lower())


def install_version(pack_dir: Path, version_id: str, *, kind: str, mc_version: str, loader: str,
                    progress=None) -> dict:
    """Install exactly this version, replacing other files of the same project."""
    v = mods._api("GET", f"/version/{version_id}")
    folder = pack_dir / ("mods" if kind == "mod" else mods._kind_folder(kind, loader))
    exts = mods.KIND_EXTS[kind]
    files = mods._jars(folder, include_disabled=True) if kind == "mod" else mods._files(folder, exts)
    existing = {p.name: p for p in files}
    found = mods._lookup([mods._sha1_file(p) for p in existing.values()]) if existing else {}
    same_project = [name for name, p in existing.items()
                    if found.get(mods._sha1_file(p), {}).get("project_id") == v["project_id"]]
    name = mods._download_any(mods._primary_file(v), folder, exts)
    for old in same_project:
        if old != name:
            (folder / old).unlink(missing_ok=True)
    added = [name]
    if kind == "mod":
        installed = mods._installed_project_ids(folder)
        for dep in v.get("dependencies") or []:
            pid = dep.get("project_id")
            if dep.get("dependency_type") == "required" and pid and pid not in installed:
                added += mods.install(folder, pid, mc_version=mc_version, loader=loader)
    if progress:
        progress(f"Installed {name}", 1, 1)
    return {"added": added}


def pins(pack_dir: Path) -> Dict[str, str]:
    data = packs._read(pack_dir) or {}
    return dict(data.get("pins") or {})


def set_pin(pack_dir: Path, project_id: str, version_id: Optional[str]) -> Dict[str, str]:
    data = packs._read(pack_dir)
    if data is None:
        raise ValueError("Not a modpack folder")
    p = dict(data.get("pins") or {})
    if version_id:
        p[project_id] = version_id
    else:
        p.pop(project_id, None)
    data["pins"] = p
    packs._write(pack_dir, data)
    return p


def dependencies(project_id: str, *, loader: Optional[str] = None, mc: Optional[str] = None) -> List[dict]:
    """What the newest matching version needs (required first)."""
    vs = mods._api("GET", f"/project/{project_id}/version")
    if loader:
        vs = [v for v in vs if loader in v.get("loaders", [])] or vs
    if mc:
        vs = [v for v in vs if mc in v.get("game_versions", [])] or vs
    if not vs:
        return []
    deps = [d for d in vs[0].get("dependencies", []) if d.get("project_id") and d.get("dependency_type") != "embedded"]
    if not deps:
        return []
    order = {"required": 0, "optional": 1, "incompatible": 2}
    projects = {p["id"]: p for p in mods._api("GET", "/projects", {"ids": json.dumps(sorted({d["project_id"] for d in deps}))})}
    out = [{"id": d["project_id"], "title": projects.get(d["project_id"], {}).get("title", d["project_id"]),
            "icon_url": projects.get(d["project_id"], {}).get("icon_url"), "type": d["dependency_type"]} for d in deps]
    return sorted(out, key=lambda d: order.get(d["type"], 9))
