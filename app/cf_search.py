"""CurseForge without an API key: you search on CurseForge's own site (in Firefox), paste
the link of what you want, and MC Helper finds the right file for your pack through
CFWidget and downloads it from CurseForge's file servers."""
import json
import re
from typing import Optional
from urllib.parse import quote, urlencode, urlsplit

import mods

CLASS_FOR_KIND = {"mod": "mc-mods", "resourcepack": "texture-packs", "shader": "shaders",
                  "datapack": "data-packs", "modpack": "modpacks"}
KIND_FOR_CLASS = {v: k for k, v in CLASS_FOR_KIND.items()}
FLAVOR_IDS = {"forge": 1, "fabric": 4, "quilt": 5, "neoforge": 6}
LOADER_WORDS = {"forge": "forge", "fabric": "fabric", "neoforge": "neoforge", "quilt": "quilt"}
WIDGET = "https://api.cfwidget.com/"


def search_url(kind: str, query: str, mc: Optional[str], loader: Optional[str]) -> str:
    """CurseForge's own search page, filtered to this pack where it can be."""
    params = {"page": 1, "pageSize": 20, "sortBy": "relevancy" if query else "popularity",
              "class": CLASS_FOR_KIND.get(kind, "mc-mods")}
    if mc and kind != "modpack":
        params["version"] = mc
    if loader in FLAVOR_IDS and kind == "mod":
        params["gameFlavorsIds"] = FLAVOR_IDS[loader]
    if query:
        params["search"] = query
    return "https://www.curseforge.com/minecraft/search?" + urlencode(params)


def parse_link(text: str) -> dict:
    """{"path": CFWidget path, "file_id": int|None} from a CurseForge address (or a project id)."""
    text = (text or "").strip()
    if re.fullmatch(r"\d{2,10}", text):
        return {"path": text, "file_id": None}
    if "://" not in text:
        text = "https://" + text
    parts = urlsplit(text)
    if not (parts.hostname or "").endswith("curseforge.com"):
        raise ValueError("That isn't a CurseForge address (like https://www.curseforge.com/minecraft/mc-mods/jei)")
    bits = [b for b in parts.path.split("/") if b]
    if len(bits) >= 3 and bits[0] == "minecraft" and bits[1] in KIND_FOR_CLASS:
        file_id = int(bits[4]) if len(bits) >= 5 and bits[3] in ("files", "download") and bits[4].isdigit() else None
        return {"path": f"minecraft/{bits[1]}/{bits[2]}", "file_id": file_id}
    if len(bits) >= 2 and bits[0] == "projects" and bits[1].isdigit():
        return {"path": bits[1], "file_id": None}
    raise ValueError("Paste the address of a mod, resource pack, shader, data pack or modpack page on CurseForge")


def _kind_of(widget: dict, path: str) -> Optional[str]:
    bits = path.split("/")
    if len(bits) == 3:
        return KIND_FOR_CLASS.get(bits[1])
    t = (widget.get("type") or "").lower()
    return {"mods": "mod", "resource packs": "resourcepack", "shaders": "shader", "data packs": "datapack",
            "modpacks": "modpack"}.get(t)


def lookup(link: str) -> dict:
    """What a CurseForge link points at: title, kind, and its files (newest first)."""
    where = parse_link(link)
    try:
        status, _h, data = mods._submit("GET", WIDGET + quote(where["path"], safe="/"), {}, None, timeout=60)
    except mods.relay.RelayError as e:
        raise mods.ModError(str(e))
    if status == 404:
        raise mods.ModError("CurseForge (via CFWidget) doesn't know that project — check the address")
    if status != 200:
        raise mods.ModError(f"CFWidget answered HTTP {status} — try again in a moment")
    w = json.loads(data)
    files = sorted(w.get("files") or [], key=lambda f: f.get("uploaded_at") or "", reverse=True)
    return {"id": w.get("id"), "title": w.get("title"), "summary": w.get("summary") or "",
            "icon": w.get("thumbnail"), "url": (w.get("urls") or {}).get("curseforge"),
            "kind": _kind_of(w, where["path"]), "file_id": where["file_id"],
            "files": [{"id": f["id"], "name": f.get("name"), "type": f.get("type"), "versions": f.get("versions") or [],
                       "size": f.get("filesize") or 0, "date": f.get("uploaded_at")} for f in files if f.get("id")]}


def fits(f: dict, kind: str, mc: str, loader: str) -> bool:
    versions = {str(v).lower() for v in f.get("versions") or []}
    if mc and mc.lower() not in versions:
        return False
    if kind == "mod" and loader in LOADER_WORDS:
        return LOADER_WORDS[loader] in versions
    return True


def best_file(info: dict, kind: str, mc: str, loader: str):
    """The file to install: the one the link named, else the newest release that fits."""
    if info.get("file_id"):
        return next((f for f in info["files"] if f["id"] == info["file_id"]), None)
    fitting = [f for f in info["files"] if kind == "modpack" or fits(f, kind, mc, loader)]
    return next((f for f in fitting if f.get("type") == "release"), fitting[0] if fitting else None)


def download(project_id: int, f: dict) -> bytes:
    """A file straight from CurseForge's file servers (by its name; no website, no bot check)."""
    import curseforge
    tried = []
    # its size, so the bar shows "x / y MB" (from the page; else CFWidget, which lists every file)
    size = int(f.get("size") or 0) or int((curseforge._widget(int(project_id)).get(int(f["id"])) or {}).get("size") or 0)
    mods.relay.CONTENT_METER.expect(size)
    got = curseforge._from_file_servers({"projectID": project_id, "fileID": f["id"]}, f["name"], tried)
    if not got:
        raise mods.ModError("Couldn't download it from CurseForge: " + "; ".join(tried))
    return got[1]
