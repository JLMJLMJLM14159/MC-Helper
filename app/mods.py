"""Modrinth mod management for the one Fabric profile. All requests go through the relay.

No local database: what's installed is worked out from the jars' SHA-1 hashes.
"""
import hashlib
import json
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


def _submit(method, url, headers, body, timeout=120):
    return (SUBMIT or relay.RELAY.submit)(method, url, headers, body, timeout=timeout)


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
    if not 200 <= status < 300:
        raise ModError(f"Modrinth answered HTTP {status}")
    return json.loads(res)


def _sha1_file(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _jars(mods_dir: Path) -> List[Path]:
    if not mods_dir.is_dir():
        return []
    return sorted(p for p in mods_dir.iterdir() if p.is_file() and p.suffix == ".jar")


def _primary_file(version: dict) -> dict:
    files = version.get("files") or []
    if not files:
        raise ModError("This mod version has no files")
    return next((f for f in files if f.get("primary")), files[0])


def _safe_name(name: str) -> bool:
    return bool(name) and name == os.path.basename(name) and name not in (".", "..") \
        and "/" not in name and "\\" not in name and name.endswith(".jar")


def _download(file: dict, mods_dir: Path) -> str:
    name = file.get("filename", "")
    if not _safe_name(name):
        raise ModError(f"Refusing unsafe file name from Modrinth: {name!r}")
    try:
        status, _, data = _submit("GET", file["url"], {}, None, timeout=600)
    except relay.RelayError as e:
        raise ModError(str(e))
    if status != 200:
        raise ModError(f"Download failed (HTTP {status}): {name}")
    expected = (file.get("hashes") or {}).get("sha1")
    if expected and hashlib.sha1(data).hexdigest() != expected:
        raise ModError(f"Download was corrupted (hash mismatch): {name}")
    mods_dir.mkdir(parents=True, exist_ok=True)
    part = mods_dir / (name + ".part")
    part.write_bytes(data)
    os.replace(part, mods_dir / name)
    return name


def _lookup(hashes: List[str]) -> dict:
    if not hashes:
        return {}
    return _api("POST", "/version_files", body={"hashes": hashes, "algorithm": "sha1"})


def _installed_project_ids(mods_dir: Path) -> Set[str]:
    found = _lookup([_sha1_file(p) for p in _jars(mods_dir)])
    return {v["project_id"] for v in found.values()}


def list_mods(mods_dir: Path, *, mc_version: str, loader: str) -> List[dict]:
    jars = _jars(mods_dir)
    if not jars:
        return []
    by_hash = {_sha1_file(p): p.name for p in jars}
    hashes = list(by_hash)
    current = _lookup(hashes)
    latest = _api("POST", "/version_files/update", body={
        "hashes": hashes, "algorithm": "sha1",
        "loaders": [loader], "game_versions": [mc_version]})
    pids = sorted({v["project_id"] for v in current.values()})
    projects = {p["id"]: p for p in _api("GET", "/projects", {"ids": json.dumps(pids)})} if pids else {}

    out = []
    for h, name in by_hash.items():
        v = current.get(h)
        entry = {"file": name, "sha1": h, "project_id": None, "title": name,
                 "version_number": None, "icon_url": None, "update": None}
        if v:
            proj = projects.get(v["project_id"], {})
            entry.update(project_id=v["project_id"], title=proj.get("title", name),
                         version_number=v.get("version_number"), icon_url=proj.get("icon_url"))
            new = latest.get(h)
            if new and new["id"] != v["id"]:
                f = _primary_file(new)
                entry["update"] = {"version_id": new["id"], "version_number": new.get("version_number"),
                                   "file_url": f["url"], "filename": f["filename"],
                                   "sha1": (f.get("hashes") or {}).get("sha1")}
        out.append(entry)
    out.sort(key=lambda m: m["title"].lower())
    return out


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


def update_all(mods_dir: Path, *, mc_version: str, loader: str, progress=None) -> int:
    count = 0
    pending = [m for m in list_mods(mods_dir, mc_version=mc_version, loader=loader) if m["update"]]
    for m in pending:
        up = m["update"]
        new_name = _download({"url": up["file_url"], "filename": up["filename"],
                              "hashes": {"sha1": up["sha1"]} if up["sha1"] else {}}, mods_dir)
        if new_name != m["file"]:
            (mods_dir / m["file"]).unlink(missing_ok=True)
        count += 1
        if progress:
            progress(f"Updating {m['title']}…", count, len(pending))
    return count
