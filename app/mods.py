"""Modrinth mod management for the one Fabric profile. All requests go through the relay.

No local database: what's installed is worked out from the jars' SHA-1 hashes.
"""
import hashlib
import json
import re
import os
from pathlib import Path
from typing import List, Optional, Set
from urllib.parse import urlencode

import relay

API = "https://api.modrinth.com/v2"
LOADER_NAMES = {"fabric": "Fabric", "neoforge": "NeoForge", "forge": "Forge"}

# Replaced in tests. Signature: (method, url, headers, body, timeout=...) -> (status, headers, bytes)
SUBMIT = None


class ModError(Exception):
    pass


class NotFound(ModError):
    """Modrinth answered 404."""


def _submit(method, url, headers, body, timeout=120, meter=None):
    return (SUBMIT or relay.RELAY.submit)(method, url, headers, body, timeout=timeout, meter=meter)


def _fetch_file(file: dict) -> bytes:
    """Download one file through the relay, counted on the content progress bar
    (or use a copy given back through 'Download elsewhere')."""
    import store
    cached = store.pop_bytes((file.get("hashes") or {}).get("sha1"))
    if cached is not None:
        return cached
    relay.CONTENT_METER.expect(file.get("size") or 0)
    try:
        status, _, data = _submit("GET", file["url"], {}, None, timeout=600, meter=relay.CONTENT_METER)
    except relay.RelayError as e:
        raise ModError(str(e))
    if status != 200:
        raise ModError(f"Download failed (HTTP {status}): {file.get('filename') or file['url']}")
    return data


def _api(method: str, path: str, params: Optional[dict] = None, body=None):
    url = API + path + ("?" + urlencode(params) if params else "")
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")
    try:
        status, _, res = _submit(method, url, headers, data)
    except relay.RelayError as e:
        raise ModError(str(e))
    if status == 404:
        raise NotFound("Modrinth answered HTTP 404")
    if not 200 <= status < 300:
        raise ModError(f"Modrinth answered HTTP {status}")
    return json.loads(res)


def _sha1_file(path: Path) -> str:
    import infocache
    return infocache.file_sha1(path, _sha1_compute)


def _sha1_compute(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


DISABLED = ".disabled"  # Prism / Modrinth App convention: name.jar.disabled


def _jars(mods_dir: Path, *, include_disabled: bool = False) -> List[Path]:
    if not mods_dir.is_dir():
        return []
    return sorted(p for p in mods_dir.iterdir() if p.is_file() and
                  (p.suffix == ".jar" or (include_disabled and p.name.endswith(".jar" + DISABLED))))


def _primary_file(version: dict) -> dict:
    files = version.get("files") or []
    if not files:
        raise ModError("This mod version has no files")
    return next((f for f in files if f.get("primary")), files[0])


def _safe_name(name: str) -> bool:
    return bool(name) and name == os.path.basename(name) and name not in (".", "..") \
        and "/" not in name and "\\" not in name and (name.endswith(".jar") or name.endswith(".jar" + DISABLED))


def _download(file: dict, mods_dir: Path) -> str:
    name = file.get("filename", "")
    if not _safe_name(name):
        raise ModError(f"Refusing unsafe file name from Modrinth: {name!r}")
    data = _fetch_file(file)
    expected = (file.get("hashes") or {}).get("sha1")
    if expected and hashlib.sha1(data).hexdigest() != expected:
        raise ModError(f"Download was corrupted (hash mismatch): {name}")
    mods_dir.mkdir(parents=True, exist_ok=True)
    part = mods_dir / (name + ".part")
    part.write_bytes(data)
    os.replace(part, mods_dir / name)
    return name


def _lookup(hashes: List[str]) -> dict:
    """SHA-1 -> Modrinth version, remembered (infocache) so each file is only asked about once."""
    import infocache
    hashes = list(dict.fromkeys(h for h in hashes if h))
    if not hashes:
        return {}
    known, missing = infocache.versions(hashes)
    if missing:
        fresh = _api("POST", "/version_files", body={"hashes": missing, "algorithm": "sha1"})
        infocache.put_versions(missing, fresh)
        known.update({h: v for h, v in fresh.items() if h in missing})
    return known


def _projects(pids: List[str]) -> dict:
    """project id -> {id, title, icon_url}, remembered for a week."""
    import infocache
    pids = sorted(set(pids))
    if not pids:
        return {}
    known, missing = infocache.projects(pids)
    if missing:
        fresh = _api("GET", "/projects", {"ids": json.dumps(missing)})
        infocache.put_projects(fresh)
        known.update({p["id"]: p for p in fresh})
    return known


def _installed_project_ids(mods_dir: Path) -> Set[str]:
    found = _lookup([_sha1_file(p) for p in _jars(mods_dir, include_disabled=True)])
    return {v["project_id"] for v in found.values()}


def list_mods(mods_dir: Path, *, mc_version: str, loader: str) -> List[dict]:
    jars = _jars(mods_dir, include_disabled=True)
    if not jars:
        return []
    # One entry per file: the same mod under two names shows twice (not merged into one).
    found = [(_sha1_file(p), p.name) for p in jars]
    hashes = sorted({h for h, _ in found})
    current = _lookup(hashes)
    latest = _api("POST", "/version_files/update", body={
        "hashes": hashes, "algorithm": "sha1",
        "loaders": [loader], "game_versions": [mc_version]})
    pids = sorted({v["project_id"] for v in current.values()})
    projects = _projects(pids)

    out = []
    for h, name in found:
        v = current.get(h)
        entry = {"file": name, "sha1": h, "project_id": None, "title": name, "disabled": name.endswith(DISABLED),
                 "version_number": None, "version_id": None, "icon_url": None, "update": None}
        if v:
            proj = projects.get(v["project_id"], {})
            entry.update(project_id=v["project_id"], title=proj.get("title", name), version_id=v["id"],
                         version_number=v.get("version_number"), icon_url=proj.get("icon_url"))
            new = latest.get(h)
            if new and new["id"] != v["id"]:
                f = _primary_file(new)
                entry["update"] = {"version_id": new["id"], "version_number": new.get("version_number"),
                                   "file_url": f["url"], "filename": f["filename"], "size": f.get("size"),
                                   "sha1": (f.get("hashes") or {}).get("sha1"),
                                   # mods the new version needs (installed with the update if missing)
                                   "requires": [d["project_id"] for d in new.get("dependencies") or []
                                                if d.get("dependency_type") == "required" and d.get("project_id")]}
        out.append(entry)
    out.sort(key=lambda m: m["title"].lower())
    return out


def toggle(mods_dir: Path, file: str) -> str:
    """Turn a mod off (rename to .jar.disabled) or back on. Returns the new file name."""
    if not _safe_name(file) or not (mods_dir / file).is_file():
        raise ValueError(f"Not a mod file: {file!r}")
    new = file[:-len(DISABLED)] if file.endswith(DISABLED) else file + DISABLED
    if (mods_dir / new).exists():
        raise ValueError(f"{new} already exists")
    os.rename(mods_dir / file, mods_dir / new)
    return new


def search(query: str, *, mc_version: str, loader: str) -> List[dict]:
    facets = [[f"categories:{loader}"], [f"versions:{mc_version}"], ["project_type:mod"]]
    res = _api("GET", "/search", {"query": query, "facets": json.dumps(facets), "limit": 20})
    return [{"project_id": h["project_id"], "title": h["title"], "description": h.get("description", ""),
             "icon_url": h.get("icon_url"), "installed": False} for h in res.get("hits", [])]


def install(mods_dir: Path, project_id: str, *, mc_version: str, loader: str,
            progress=None, _seen: Optional[Set[str]] = None, _installed: Optional[Set[str]] = None,
            _count: Optional[dict] = None) -> List[str]:
    """Install the newest version of a project for this pack, plus its required dependencies.

    progress(label, done, total) is called after each file; total grows as dependencies
    are discovered."""
    if _installed is None:
        _installed = _installed_project_ids(mods_dir)
    count = _count if _count is not None else {"done": 0, "total": 1}
    seen = _seen if _seen is not None else set()
    if project_id in _installed or project_id in seen:
        return []
    seen.add(project_id)
    versions = _api("GET", f"/project/{project_id}/version",
                    {"loaders": json.dumps([loader]), "game_versions": json.dumps([mc_version])})
    if not versions:
        raise ModError(f"No version of this mod for Minecraft {mc_version} with {LOADER_NAMES.get(loader, loader)}")
    version = versions[0]
    file = _primary_file(version)
    added = [_download(file, mods_dir)]
    _installed.add(project_id)
    count["done"] += 1
    deps = [d["project_id"] for d in version.get("dependencies") or []
            if d.get("dependency_type") == "required" and d.get("project_id")
            and d["project_id"] not in _installed and d["project_id"] not in seen]
    count["total"] += len(deps)
    if progress:
        progress(f"Installed {version.get('name') or file['filename']}", count["done"], count["total"])
    for dep in deps:
        added += install(mods_dir, dep, mc_version=mc_version, loader=loader, progress=progress,
                         _seen=seen, _installed=_installed, _count=count)
    return added


def remove(mods_dir: Path, file: str) -> None:
    if not _safe_name(file) or not (mods_dir / file).is_file():
        raise ValueError(f"Not a mod file: {file!r}")
    (mods_dir / file).unlink()


def update_all(mods_dir: Path, *, mc_version: str, loader: str, progress=None, skip=(), only=None) -> int:
    """Update every mod with a newer version, except disabled ones and project ids in `skip` (pins).
    `only`: just these file names (the ones ticked in the list)."""
    count = 0
    pending = [m for m in list_mods(mods_dir, mc_version=mc_version, loader=loader)
               if m["update"] and not m["disabled"] and m["project_id"] not in skip
               and (only is None or m["file"] in only)]
    needed: List[str] = []  # mods the new versions need that aren't installed
    installed = _installed_project_ids(mods_dir) if pending else set()
    for m in pending:
        up = m["update"]
        new_name = _download({"url": up["file_url"], "filename": up["filename"], "size": up.get("size"),
                              "hashes": {"sha1": up["sha1"]} if up["sha1"] else {}}, mods_dir)
        if new_name != m["file"]:
            (mods_dir / m["file"]).unlink(missing_ok=True)
        count += 1
        if progress:
            progress(f"Updating {m['title']}…", count, len(pending))
        needed += [pid for pid in up.get("requires") or [] if pid not in installed and pid not in needed]
    # Like a fresh install: what the new versions need comes too (with what *that* needs).
    seen: Set[str] = set()
    for pid in needed:
        install(mods_dir, pid, mc_version=mc_version, loader=loader, _seen=seen, _installed=installed,
                progress=(lambda lbl, d, t: progress(f"Adding what the update needs: {lbl}", count, len(pending)))
                if progress else None)
    return count


# ---------------------------------------------------------------------------
# Content kinds: mods, resource packs, shaders, data packs
# ---------------------------------------------------------------------------

import math

PAGE_SIZE = 20
SORTS = ("downloads", "follows", "newest", "updated")
KIND_FOLDERS = {"mod": "mods", "resourcepack": "resourcepacks", "shader": "shaderpacks",
                "datapack": "new-world-datapacks"}  # data packs go into one world each (or wait here for a new one)
PAXI_FOLDER = "config/paxi/datapacks"  # where older MC Helper put data packs for every world (still listed)
KIND_EXTS = {"mod": (".jar",), "resourcepack": (".zip",), "shader": (".zip",), "datapack": (".zip", ".jar")}
SHADER_LOADERS = ["iris", "optifine", "canvas", "vanilla"]
SHADER_MODS = {"fabric": ["iris"], "neoforge": ["iris", "oculus"], "forge": ["oculus"]}
KIND_NAMES = {"mod": "mod", "resourcepack": "resource pack", "shader": "shader", "datapack": "data pack"}


class NeedsWorld(ModError):
    """A data pack goes into one world; the page must ask which. `again`: what the page sends
    (with the world added) to install it, when that isn't the usual /api/install."""
    def __init__(self, worlds: List[str], again: Optional[dict] = None):
        super().__init__("NEEDS_WORLD")
        self.worlds = worlds
        self.again = again


NEW_WORLD_FOLDER = "new-world-datapacks"


def _kind_loaders(kind: str, loader: str) -> List[str]:
    if kind == "shader" and loader == "vanilla":
        return ["vanilla"]  # core-shader resource packs; real shader packs need Iris/OptiFine
    return {"mod": [loader], "resourcepack": ["minecraft"], "shader": SHADER_LOADERS,
            "datapack": ["datapack"]}[kind]


def _kind_folder(kind: str, loader: Optional[str]) -> str:
    if loader == "vanilla" and kind == "shader":
        return "resourcepacks"
    return KIND_FOLDERS[kind]


def _check_kind(kind: str) -> None:
    if kind not in KIND_FOLDERS:
        raise ValueError(f"Unknown kind: {kind}")


def _files(folder: Path, exts) -> List[Path]:
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.iterdir() if p.is_file() and p.suffix.lower() in exts)


def _versions(project_id: str, loaders: List[str], mc_version: str) -> List[dict]:
    return _api("GET", f"/project/{project_id}/version",
                {"loaders": json.dumps(loaders), "game_versions": json.dumps([mc_version])})


def _project_id(slug: str) -> Optional[str]:
    """The project's id, None if Modrinth has no such project. Network trouble raises ModError."""
    try:
        return _api("GET", f"/project/{slug}")["id"]
    except NotFound:
        return None


def _download_any(file: dict, folder: Path, exts) -> str:
    name = file.get("filename", "")
    if not (name and name == os.path.basename(name) and "/" not in name and "\\" not in name
            and name not in (".", "..") and os.path.splitext(name)[1].lower() in exts):
        raise ModError(f"Refusing unsafe file name from Modrinth: {name!r}")
    data = _fetch_file(file)
    expected = (file.get("hashes") or {}).get("sha1")
    if expected and hashlib.sha1(data).hexdigest() != expected:
        raise ModError(f"Download was corrupted (hash mismatch): {name}")
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / (name + ".part")
    part.write_bytes(data)
    os.replace(part, folder / name)
    return name


_CATEGORIES: dict = {}
LOADER_CATEGORIES = {"fabric", "forge", "neoforge", "quilt", "liteloader", "rift", "modloader", "minecraft",
                     "iris", "optifine", "canvas", "vanilla", "datapack", "bukkit", "paper", "spigot", "velocity"}


def categories(kind: str) -> List[dict]:
    """Modrinth's search categories for this kind, e.g. Optimization, Adventure, 16x."""
    ptype = "mod" if kind == "datapack" else kind  # data packs use the mod categories
    if not _CATEGORIES:
        for c in _api("GET", "/tag/category"):
            _CATEGORIES.setdefault(c.get("project_type"), []).append({"name": c["name"], "header": c.get("header") or ""})
    return sorted((c for c in _CATEGORIES.get(ptype, []) if c["name"] not in LOADER_CATEGORIES),
                  key=lambda c: (c["header"] != "categories", c["header"], c["name"]))


def browse(query: str, *, kind: str, mc_version: str, loader: str, sort: str = "downloads",
           page: int = 1, category: str = "") -> dict:
    """One page of Modrinth results (empty query = most popular)."""
    if kind != "modpack":
        _check_kind(kind)
    sort = sort if sort in SORTS else "downloads"
    page = max(1, int(page))
    facets = [[f"project_type:{kind}"]]
    if category:
        facets.append([f"categories:{category}"])
    if kind != "modpack":
        facets.append([f"versions:{mc_version}"])
    if kind == "mod":
        facets.append([f"categories:{loader}"])
    if kind == "shader" and loader == "vanilla":
        facets.append(["categories:vanilla"])
    if kind == "modpack":
        facets.append(["categories:fabric", "categories:neoforge", "categories:forge"])
    res = _api("GET", "/search", {"query": query or "", "facets": json.dumps(facets), "index": sort,
                                  "offset": (page - 1) * PAGE_SIZE, "limit": PAGE_SIZE})
    total = int(res.get("total_hits", 0))
    hits = [{"project_id": h["project_id"], "title": h["title"], "description": h.get("description", ""),
             "icon_url": h.get("icon_url"), "downloads": h.get("downloads", 0), "follows": h.get("follows", 0),
             "worldgen": "worldgen" in (h.get("categories") or []),
             "installed": False} for h in res.get("hits", [])]
    return {"hits": hits, "total": total, "page": page, "pages": max(1, math.ceil(total / PAGE_SIZE))}


def list_installed(pack_dir: Path, *, kind: str, mc_version: str, loader: str) -> List[dict]:
    _check_kind(kind)
    if kind == "mod":
        return list_mods(pack_dir / "mods", mc_version=mc_version, loader=loader)
    files = [(p, None) for p in _files(pack_dir / _kind_folder(kind, loader), KIND_EXTS[kind])]
    if kind == "datapack":
        files += _world_datapacks(pack_dir) + _paxi_datapacks(pack_dir)
    if not files:
        return []
    found = [(_sha1_file(p), p.name, world) for p, world in files]
    by_hash = {h: name for h, name, world in found if world is None}
    current = _lookup(sorted({h for h, _n, _w in found}))
    latest = _api("POST", "/version_files/update", body={
        "hashes": sorted(by_hash), "algorithm": "sha1",
        "loaders": _kind_loaders(kind, loader), "game_versions": [mc_version]})
    pids = sorted({v["project_id"] for v in current.values()})
    projects = _projects(pids)
    out = []
    for h, name, world in found:
        v = current.get(h)
        entry = {"file": name, "sha1": h, "project_id": None, "title": name,
                 "version_number": None, "icon_url": None, "update": None}
        if world == PAXI:
            entry["paxi"] = True  # put there by an older MC Helper: loaded into every world by Paxi
        elif world is not None:
            entry["world"] = world  # in one world only (Update all doesn't touch these)
        if v:
            proj = projects.get(v["project_id"], {})
            entry.update(project_id=v["project_id"], title=proj.get("title", name),
                         version_number=v.get("version_number"), icon_url=proj.get("icon_url"))
            new = latest.get(h) if world is None else None
            if new and new["id"] != v["id"]:
                f = _primary_file(new)
                entry["update"] = {"version_id": new["id"], "version_number": new.get("version_number"),
                                   "file_url": f["url"], "filename": f["filename"], "size": f.get("size"),
                                   "sha1": (f.get("hashes") or {}).get("sha1")}
        out.append(entry)
    out.sort(key=lambda m: (m.get("world") is not None, m["title"].lower()))
    return out


PAXI = object()  # marks data packs in the old every-world folder


def _paxi_datapacks(pack_dir: Path) -> List[tuple]:
    return [(p, PAXI) for p in _files(pack_dir / PAXI_FOLDER, KIND_EXTS["datapack"])]


def _world_datapacks(pack_dir: Path) -> List[tuple]:
    """(file, world) for data packs that live inside one world's datapacks folder."""
    saves = pack_dir / "saves"
    if not saves.is_dir():
        return []
    return [(p, w.name) for w in sorted(saves.iterdir()) if w.is_dir()
            for p in _files(w / "datapacks", KIND_EXTS["datapack"])]


def _world_dir(pack_dir: Path, world: str) -> Path:
    if not world or world != os.path.basename(world) or world in (".", "..") \
            or not (pack_dir / "saves" / world).is_dir():
        raise ValueError(f"Not a world in this modpack: {world!r}")
    return pack_dir / "saves" / world


def list_local(pack_dir: Path, *, kind: str, loader: Optional[str] = None) -> List[dict]:
    """Straight from disk, no Modrinth: file names, plus the name, icon and version MC Helper
    remembers for each file (infocache). Update checks come with the full list."""
    import infocache
    _check_kind(kind)
    folder = pack_dir / ("mods" if kind == "mod" else _kind_folder(kind, loader))
    files = _jars(folder, include_disabled=True) if kind == "mod" else _files(folder, KIND_EXTS[kind])
    found = [(p, None) for p in sorted(files, key=lambda p: p.name.lower())]
    if kind == "datapack":
        found += _world_datapacks(pack_dir) + _paxi_datapacks(pack_dir)
    shas = [_sha1_file(p) for p, _w in found]
    known, unknown = infocache.versions(shas)
    projects, _ = infocache.projects({v["project_id"] for v in known.values()}, fresh_only=False)
    out = []
    for (p, world), h in zip(found, shas):
        entry = {"file": p.name, "sha1": h, "project_id": None, "title": p.name, "version_number": None,
                 "icon_url": None, "update": None, "pending": h in unknown, "checking": h not in unknown,
                 "disabled": p.name.endswith(DISABLED)}
        if world is PAXI:
            entry["paxi"] = True
        elif world is not None:
            entry["world"] = world
        v = known.get(h)
        if v:
            proj = projects.get(v["project_id"], {})
            entry.update(project_id=v["project_id"], title=proj.get("title") or p.name, version_id=v.get("id"),
                         version_number=v.get("version_number"), icon_url=proj.get("icon_url"))
        out.append(entry)
    out.sort(key=lambda m: (m.get("world") is not None, m["title"].lower()))
    return out


def installed_project_ids(pack_dir: Path, *, kind: str, loader: Optional[str] = None) -> Set[str]:
    _check_kind(kind)
    files = _files(pack_dir / _kind_folder(kind, loader), KIND_EXTS[kind])
    if kind == "datapack":  # in any world (or the old every-world folder) counts too
        files += [p for p, _w in _world_datapacks(pack_dir)] + _files(pack_dir / PAXI_FOLDER, KIND_EXTS[kind])
    found = _lookup([_sha1_file(p) for p in files])
    return {v["project_id"] for v in found.values()}


def _worlds(pack_dir: Path) -> List[str]:
    saves = pack_dir / "saves"
    return sorted(p.name for p in saves.iterdir() if p.is_dir()) if saves.is_dir() else []


def _into_world(pack_dir: Path, file: dict, world: Optional[str], progress) -> dict:
    if world is None:
        raise NeedsWorld(_worlds(pack_dir))
    if not world or world != os.path.basename(world) or world in (".", "..") \
            or not (pack_dir / "saves" / world).is_dir():
        raise ValueError(f"Not a world in this modpack: {world!r}")
    name = _download_any(file, pack_dir / "saves" / world / "datapacks", KIND_EXTS["datapack"])
    if progress:
        progress(f"Installed {name}", 1, 1)
    return {"added": [name], "where": "world"}


def install_content(pack_dir: Path, project_id: str, *, kind: str, mc_version: str, loader: str,
                    world: Optional[str] = None, target: Optional[str] = None, progress=None) -> dict:
    """Install a mod / resource pack / shader / data pack into the pack folder.

    Data packs (every loader) go into one world each: target "world" (or a `world`) puts it
    in that world's datapacks folder (asking which world if none is given); otherwise it
    waits in new-world-datapacks/ to be added when you create a world."""
    _check_kind(kind)
    mods_dir = pack_dir / "mods"
    if loader == "vanilla" and kind == "mod":
        raise ModError("Vanilla modpacks can't have mods — make a Fabric, NeoForge or Forge modpack for those")
    if kind == "mod":
        return {"added": install(mods_dir, project_id, mc_version=mc_version, loader=loader,
                                 progress=progress), "where": "mods"}
    if kind == "datapack":
        versions = _versions(project_id, ["datapack"], mc_version)
        if not versions:
            raise ModError(f"No version of this data pack for Minecraft {mc_version}")
        file = _primary_file(versions[0])
        if target == "world" or world is not None:
            return _into_world(pack_dir, file, world, progress)
        name = _download_any(file, pack_dir / NEW_WORLD_FOLDER, KIND_EXTS[kind])
        if progress:
            progress(f"Installed {name}", 1, 1)
        return {"added": [name], "where": "new-world"}

    versions = _versions(project_id, _kind_loaders(kind, loader), mc_version)
    if not versions:
        raise ModError(f"No version of this {KIND_NAMES[kind]} for Minecraft {mc_version}")
    name = _download_any(_primary_file(versions[0]), pack_dir / _kind_folder(kind, loader), KIND_EXTS[kind])
    if progress:
        progress(f"Installed {name}", 1, 1)
    return {"added": [name], "where": KIND_FOLDERS[kind]}


def _mod_files(project_id: str, mc_version: str, loader: str, installed: Set[str], seen: Set[str], out: List[dict]) -> None:
    """The files `install` would download for a mod and its required dependencies."""
    if project_id in installed or project_id in seen:
        return
    seen.add(project_id)
    versions = _versions(project_id, [loader], mc_version)
    if not versions:
        raise ModError(f"No version of this mod for Minecraft {mc_version} with {LOADER_NAMES.get(loader, loader)}")
    out.append(_primary_file(versions[0]))
    for d in versions[0].get("dependencies") or []:
        if d.get("dependency_type") == "required" and d.get("project_id"):
            _mod_files(d["project_id"], mc_version, loader, installed, seen, out)


def plan_content(pack_dir: Path, project_id: str, *, kind: str, mc_version: str, loader: str) -> List[dict]:
    """The files installing this would download (nothing is downloaded), for 'Download elsewhere'.
    Mirrors install_content: mods bring their required dependencies."""
    _check_kind(kind)
    mods_dir = pack_dir / "mods"
    if loader == "vanilla" and kind == "mod":
        raise ModError("Vanilla modpacks can't have mods — make a Fabric, NeoForge or Forge modpack for those")
    out: List[dict] = []
    if kind == "mod":
        _mod_files(project_id, mc_version, loader, _installed_project_ids(mods_dir), set(), out)
        return out
    if kind == "datapack":
        versions = _versions(project_id, ["datapack"], mc_version)
        if not versions:
            raise ModError(f"No version of this data pack for Minecraft {mc_version}")
        return [_primary_file(versions[0])]
    versions = _versions(project_id, _kind_loaders(kind, loader), mc_version)
    if not versions:
        raise ModError(f"No version of this {KIND_NAMES[kind]} for Minecraft {mc_version}")
    return [_primary_file(versions[0])]


def remove_content(pack_dir: Path, file: str, *, kind: str, loader: Optional[str] = None,
                   world: Optional[str] = None) -> None:
    _check_kind(kind)
    if kind == "mod":
        return remove(pack_dir / "mods", file)
    if world is not None and kind != "datapack":
        raise ValueError("Only data packs live inside worlds")
    folder = _world_dir(pack_dir, world) / "datapacks" if world is not None else pack_dir / _kind_folder(kind, loader)
    if kind == "datapack" and world is None and not (folder / file).is_file() and file == os.path.basename(file):
        folder = pack_dir / PAXI_FOLDER  # one an older MC Helper put in the every-world folder
    if not file or file != os.path.basename(file) or "/" in file or "\\" in file \
            or os.path.splitext(file)[1].lower() not in KIND_EXTS[kind] or not (folder / file).is_file():
        raise ValueError(f"Not a {KIND_NAMES[kind]} file: {file!r}")
    (folder / file).unlink()


def update_all_content(pack_dir: Path, *, kind: str, mc_version: str, loader: str, progress=None, skip=(),
                       only=None) -> int:
    _check_kind(kind)
    if kind == "mod":
        return update_all(pack_dir / "mods", mc_version=mc_version, loader=loader, progress=progress, skip=skip,
                          only=only)
    folder = pack_dir / _kind_folder(kind, loader)
    pending = [m for m in list_installed(pack_dir, kind=kind, mc_version=mc_version, loader=loader)
               if m["update"] and m["project_id"] not in skip and (only is None or m["file"] in only)]
    for i, m in enumerate(pending, start=1):
        up = m["update"]
        new = _download_any({"url": up["file_url"], "filename": up["filename"], "size": up.get("size"),
                             "hashes": {"sha1": up["sha1"]} if up["sha1"] else {}}, folder, KIND_EXTS[kind])
        if new != m["file"]:
            (folder / m["file"]).unlink(missing_ok=True)
        if progress:
            progress(f"Updating {m['title']}…", i, len(pending))
    return len(pending)


def shader_support(pack_dir: Path, *, mc_version: str, loader: str) -> dict:
    """Is a shader mod installed, and if not, which one could be (None = none available)?"""
    if loader == "vanilla":
        return {"installed": True, "mod": None, "vanilla": True}
    candidates = SHADER_MODS.get(loader, [])
    ids = {slug: _project_id(slug) for slug in candidates}
    installed = _installed_project_ids(pack_dir / "mods")
    for slug, pid in ids.items():
        if pid and pid in installed:
            return {"installed": True, "mod": slug}
    for slug, pid in ids.items():
        if pid and _versions(pid, [loader], mc_version):
            return {"installed": False, "mod": slug}
    return {"installed": False, "mod": None}


NESTED_DIRS = ("META-INF/jars/", "META-INF/jarjar/")  # Fabric/Quilt, NeoForge/Forge jar-in-jar


def _norm_id(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text).lower())


LOADER_IDS = {"forge", "neoforge", "minecraft", "fabricloader", "fabric", "java", "quiltloader", "quilt", "javafml"}


def _declared_needs(z):
    """Mod ids a jar itself says it can't run without, or None if it doesn't say."""
    names = set(z.namelist())
    needs, said = set(), False
    try:
        if "fabric.mod.json" in names:
            said = True
            needs |= set((json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"), strict=False).get("depends") or {}))
        if "quilt.mod.json" in names:
            said = True
            q = json.loads(z.read("quilt.mod.json").decode("utf-8", "replace"), strict=False).get("quilt_loader") or {}
            for d in q.get("depends") or []:
                d = d if isinstance(d, dict) else {"id": d}
                if not d.get("optional"):
                    needs.add(d.get("id"))
    except (ValueError, AttributeError, TypeError):
        pass
    for toml in ("META-INF/mods.toml", "META-INF/neoforge.mods.toml"):
        if toml not in names:
            continue
        said = True
        entry = None
        for line in z.read(toml).decode("utf-8", "replace").splitlines() + ["[[end]]"]:
            if re.match(r"\s*\[", line):
                if entry and entry.get("id") and (entry.get("mandatory") or entry.get("required")):
                    needs.add(entry["id"])
                entry = {} if re.match(r"\s*\[\[\s*dependencies", line) else None
                continue
            if entry is None:
                continue
            m = re.match(r'\s*(modId|mandatory|type)\s*=\s*"?([^"#\s]+)"?', line)
            if m:
                key, val = m.group(1), m.group(2).lower()
                if key == "modId":
                    entry["id"] = m.group(2)
                elif key == "mandatory":
                    entry["mandatory"] = val == "true"
                elif key == "type":
                    entry["required"] = val == "required"
    if not said:
        return None
    return sorted({_norm_id(n) for n in needs if n} - LOADER_IDS)


def _same_mod(slug_id: str, mod_id: str) -> bool:
    """A Modrinth slug and a mod id that name the same mod ("architecturyapi" / "architectury")."""
    a, b = sorted((slug_id, mod_id), key=len)
    return a == b or (len(a) >= 5 and b.startswith(a))


def _declared_ids(z) -> Set[str]:
    """Mod ids a jar says it is (or stands in for): fabric.mod.json id/provides,
    quilt.mod.json, and the [[mods]] entries of (neoforge.)mods.toml."""
    ids = set()
    names = set(z.namelist())
    try:
        if "fabric.mod.json" in names:
            m = json.loads(z.read("fabric.mod.json").decode("utf-8", "replace"), strict=False)
            ids |= {m.get("id")} | set(m.get("provides") or [])
        if "quilt.mod.json" in names:
            q = (json.loads(z.read("quilt.mod.json").decode("utf-8", "replace"), strict=False).get("quilt_loader") or {})
            ids |= {q.get("id")} | {p if isinstance(p, str) else (p or {}).get("id") for p in q.get("provides") or []}
    except (ValueError, AttributeError, TypeError):
        pass
    for toml in ("META-INF/mods.toml", "META-INF/neoforge.mods.toml"):
        if toml in names:
            section = None
            for line in z.read(toml).decode("utf-8", "replace").splitlines():
                head = re.match(r"\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(#.*)?$", line)
                if head:
                    section = head.group(1)
                    continue
                got = re.match(r'\s*modId\s*=\s*"([^"]+)"', line)
                if got and section == "mods":
                    ids.add(got.group(1))
    return {_norm_id(i) for i in ids if i}


def _inside(path: Path, sha: str) -> dict:
    """What a jar carries and declares, remembered per jar: {"h": SHA-1s of the mods
    inside it (jar-in-jar), "ids": mod ids it and those declare}."""
    import infocache
    import io
    import zipfile
    known = infocache.nested(sha)
    if isinstance(known, dict):
        return known
    hashes, ids, needs = [], set(), None
    try:
        with zipfile.ZipFile(path) as z:
            ids |= _declared_ids(z)
            needs = _declared_needs(z)
            for n in z.namelist():
                if n.endswith(".jar") and n.startswith(NESTED_DIRS) and z.getinfo(n).file_size < 64 * 1024 * 1024:
                    data = z.read(n)
                    hashes.append(hashlib.sha1(data).hexdigest())
                    try:
                        with zipfile.ZipFile(io.BytesIO(data)) as inner:
                            ids |= _declared_ids(inner)
                    except zipfile.BadZipFile:
                        pass
    except (zipfile.BadZipFile, OSError, KeyError):
        pass
    info = {"h": hashes, "ids": sorted(ids), "needs": needs}
    infocache.put_nested(sha, info)
    return info


def warnings(mods_dir: Path, loader: Optional[str] = None) -> List[dict]:
    """Problems Modrinth's dependency data can see: a required mod missing or turned off,
    and two installed mods marked incompatible with each other.

    Not counted as missing: mods another mod carries inside itself (jar-in-jar), and
    dependencies listed for a different loader (a version made for Fabric and NeoForge
    lists the needs of both)."""
    jars = _jars(mods_dir, include_disabled=True)
    if not jars:
        return []
    by_hash = {_sha1_file(p): p for p in jars}
    found = _lookup(list(by_hash))
    enabled, disabled = {}, set()
    for h, v in found.items():
        if by_hash[h].name.endswith(DISABLED):
            disabled.add(v["project_id"])
        else:
            enabled[v["project_id"]] = v
    on = {h: _inside(p, h) for h, p in by_hash.items() if not p.name.endswith(DISABLED)}
    inside = [n for info in on.values() for n in info["h"]]
    carried = {v["project_id"] for v in _lookup(inside).values()} if inside else set()
    have = set(enabled) | carried
    local_ids = {i for info in on.values() for i in info["ids"]}  # every enabled jar, even ones Modrinth doesn't know
    problems = []
    for pid, v in enabled.items():
        for dep in v.get("dependencies") or []:
            other = dep.get("project_id")
            if not other or other == pid:
                continue
            kind = dep.get("dependency_type")
            if kind == "required" and other not in have:
                problems.append({"type": "disabled" if other in disabled else "missing", "mod_id": pid, "other_id": other})
            elif kind == "incompatible" and other in enabled:
                problems.append({"type": "conflict", "mod_id": pid, "other_id": other})
    if not problems:
        return []
    ids = sorted({p["mod_id"] for p in problems} | {p["other_id"] for p in problems})
    projects = {p["id"]: p for p in _api("GET", "/projects", {"ids": json.dumps(ids)})}

    jar_of = {v["project_id"]: h for h, v in found.items() if h in on}

    def really_missing(p):
        proj = projects.get(p["other_id"])
        if proj is None:
            return False  # gone from Modrinth: nothing to install anyway
        if loader and proj.get("loaders") and loader not in proj["loaders"]:
            return False  # needed on another loader only
        slug = _norm_id(proj.get("slug") or "")
        if slug in local_ids:
            return False  # a mod with that id is here already (or one that stands in for it)
        needs = (on.get(jar_of.get(p["mod_id"])) or {}).get("needs")
        if needs is not None and not any(_same_mod(slug, n) for n in needs):
            return False  # Modrinth lists it, but the mod's own file doesn't need it
        return True
    problems = [p for p in problems if p["type"] == "conflict" or really_missing(p)]
    if not problems:
        return []
    for p in problems:
        p["mod"] = (projects.get(p["mod_id"]) or {}).get("title", p["mod_id"])
        p["other"] = (projects.get(p["other_id"]) or {}).get("title", p["other_id"])
    return sorted(problems, key=lambda p: (p["type"], p["mod"].lower(), p["other"].lower()))


# ---------------------------------------------------------------------------
# "Add a file…": a file from your PC goes into the right folder (or is refused)
# ---------------------------------------------------------------------------

import zipfile

KIND_LABELS = {"mod": "mod", "resourcepack": "resource pack", "shader": "shader", "datapack": "data pack"}
_MOD_INFO = {"fabric.mod.json": "fabric", "quilt.mod.json": "quilt", "META-INF/mods.toml": "forge",
             "META-INF/neoforge.mods.toml": "neoforge", "mcmod.info": "forge"}
_LOADS = {"fabric": {"fabric"}, "quilt": {"quilt", "fabric"}, "forge": {"forge"}, "neoforge": {"neoforge", "forge"}}


def classify_file(path: Path, name: str, loader: str) -> str:
    """mod / resourcepack / shader / datapack, or ModError saying why it's none of them (or won't work here)."""
    ext = os.path.splitext(name)[1].lower()
    if ext == ".mrpack":
        raise ModError(f"{name} is a modpack — use “Import .mrpack / CurseForge zip” (in the modpack list) for it")
    if ext not in (".jar", ".zip"):
        raise ModError(f"{name} isn't a mod, resource pack, shader or data pack (those are .jar or .zip files)")
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
    except (zipfile.BadZipFile, OSError):
        raise ModError(f"{name} isn't a mod, resource pack, shader or data pack (it isn't a proper .{ext[1:]} file)")
    tops = {n.split("/", 1)[0] for n in names}
    made_for = {lo for f, lo in _MOD_INFO.items() if f in names}
    if made_for:
        if loader == "vanilla":
            raise ModError(f"{name} is a mod, but this modpack has no mod loader (it's plain Minecraft)")
        if not made_for & _LOADS.get(loader, {loader}):
            want = " or ".join(sorted(LOADER_NAMES.get(m, m.capitalize()) for m in made_for))
            raise ModError(f"{name} is a {want} mod — this modpack uses {LOADER_NAMES.get(loader, loader)}")
        return "mod"
    if "manifest.json" in names and "overrides" in tops:
        raise ModError(f"{name} is a CurseForge modpack — use “Import .mrpack / CurseForge zip” (in the modpack list) for it")
    if "shaders" in tops:
        return "shader"
    if "pack.mcmeta" in names:
        if "data" in tops and "assets" not in tops:
            return "datapack"
        if "assets" in tops:
            return "resourcepack"
    raise ModError(f"{name} isn't a mod, resource pack, shader or data pack — nothing inside says what it is")


def add_file(pack_dir: Path, path: Path, name: str, *, loader: str) -> dict:
    """Copy a file you picked into the folder it belongs in. {"kind", "file", "folder", "replaced"}."""
    name = os.path.basename(name.replace("\\", "/")).strip()
    if not name or name in (".", "..") or name.startswith("."):
        raise ModError("That file has no usable name")
    kind = classify_file(path, name, loader)
    if kind == "mod" and name.lower().endswith(".zip"):
        raise ModError(f"{name} looks like a mod but mods are .jar files — rename it to .jar if you're sure")
    folder_name = "mods" if kind == "mod" else _kind_folder(kind, loader)
    folder = pack_dir / folder_name
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    replaced = target.exists() or (kind == "mod" and (folder / (name + ".disabled")).exists())
    if kind == "mod":
        (folder / (name + ".disabled")).unlink(missing_ok=True)  # a turned-off copy: this one replaces it
    import shutil
    shutil.copyfile(path, target)
    return {"kind": kind, "file": name, "folder": folder_name, "replaced": replaced}
