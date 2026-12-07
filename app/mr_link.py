"""A pasted Modrinth link (like the CurseForge box): what it points at and whether it fits.

Works with links such as
  https://modrinth.com/mod/sodium
  https://modrinth.com/modpack/fabulously-optimized/version/6.2.0
  modrinth.com/datapack/terralith/versions
(a bare name typed on its own is a search, not a link).
"""
import re
from typing import Optional

import mods

LINK = re.compile(
    r"(?:^|[/.])modrinth\.com/(mod|modpack|resourcepack|shader|datapack|plugin|project)/"
    r"([A-Za-z0-9_.\-]+)(?:/version/([A-Za-z0-9_.\-+]+))?", re.I)
NOT_A_LINK = "That isn't a Modrinth link — it should look like https://modrinth.com/mod/sodium"


def parse(text: str):
    """(kind from the address or None, slug, version or None); ValueError if it isn't a Modrinth link."""
    m = LINK.search((text or "").strip())
    if not m:
        raise ValueError(NOT_A_LINK)
    kind, slug, ver = m.group(1).lower(), m.group(2), m.group(3)
    return (None if kind == "project" else kind), slug, ver


def is_link(text: str) -> bool:
    return bool(LINK.search((text or "").strip()))


def _kind_of(p: dict, from_link: Optional[str]) -> str:
    t = p.get("project_type") or "mod"
    loaders = set(p.get("loaders") or [])
    if from_link == "datapack" or (t == "mod" and loaders and loaders <= {"datapack"}):
        return "datapack"
    if from_link == "plugin" or (t == "mod" and loaders and loaders <= {"bukkit", "spigot", "paper", "purpur",
                                                                         "folia", "sponge", "bungeecord",
                                                                         "velocity", "waterfall"}):
        return "plugin"
    return t if t in ("mod", "modpack", "resourcepack", "shader") else "mod"


def _version(slug: str, project_id: str, ver: str) -> Optional[dict]:
    try:
        v = mods._api("GET", f"/version/{ver}")
        if v.get("project_id") == project_id:
            return v
    except mods.NotFound:
        pass
    try:  # by version number, straight from Modrinth (also finds unlisted versions, which the list leaves out)
        v = mods._api("GET", f"/project/{slug}/version/{ver}")
        if v.get("project_id") == project_id and v.get("id"):
            return v
    except mods.NotFound:
        pass
    for v in mods._api("GET", f"/project/{slug}/version"):  # links often use the version number
        if ver in (v.get("id"), v.get("version_number")):
            return v
    return None


def lookup(text: str) -> dict:
    link_kind, slug, ver = parse(text)
    try:
        p = mods._api("GET", f"/project/{slug}")
    except mods.NotFound:
        raise ValueError(f"Modrinth has nothing called “{slug}” — check the link")
    kind = _kind_of(p, link_kind)
    if kind == "plugin":
        raise ValueError(f"{p.get('title') or slug} is a server plugin — it doesn't run in your own game")
    out = {"project_id": p["id"], "slug": p.get("slug") or slug, "title": p.get("title") or slug,
           "description": p.get("description") or "", "icon_url": p.get("icon_url"),
           "downloads": p.get("downloads", 0), "worldgen": "worldgen" in (p.get("categories") or []),
           "kind": kind, "game_versions": p.get("game_versions") or [], "loaders": p.get("loaders") or [],
           "url": f"https://modrinth.com/{kind}/{p.get('slug') or slug}", "version": None}
    if ver:
        v = _version(slug, p["id"], ver)
        if v is None:
            raise ValueError(f"{out['title']} has no version “{ver}” — check the link")
        f = mods._primary_file(v) if v.get("files") else {}
        out["version"] = {"id": v["id"], "version_number": v.get("version_number"), "name": v.get("name"),
                          "game_versions": v.get("game_versions") or [], "loaders": v.get("loaders") or [],
                          "size": f.get("size")}
    return out


def fit_note(info: dict, mc_version: str, loader: str, *, of_version: bool = False) -> Optional[str]:
    """Why it (or the version the link names) won't work in this modpack; None when it fits."""
    kind = info["kind"]
    src = info["version"] if of_version else info
    if kind == "modpack" or not src:
        return None
    what = "This version" if of_version else info["title"]
    if mc_version not in src["game_versions"]:
        return f"{what} isn't made for Minecraft {mc_version}."
    if kind == "mod" and loader not in src["loaders"]:
        return f"{what} isn't made for {mods.LOADER_NAMES.get(loader, loader)}."
    return None
