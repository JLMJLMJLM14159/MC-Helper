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
            _seen: Optional[Set[str]] = None, _installed: Optional[Set[str]] = None) -> List[str]:
    """Install the newest version of a project for this pack, plus its required dependencies."""
    if _installed is None:
        _installed = _installed_project_ids(mods_dir)
    seen = _seen if _seen is not None else set()
    if project_id in _installed or project_id in seen:
        return []
    seen.add(project_id)
    versions = _api("GET", f"/project/{project_id}/version",
                    {"loaders": json.dumps([loader]), "game_versions": json.dumps([mc_version])})
    if not versions:
        raise ModError(f"No version of this mod for Minecraft {mc_version} with {LOADER_NAMES.get(loader, loader)}")
    version = versions[0]
    added = [_download(_primary_file(version), mods_dir)]
    _installed.add(project_id)
    for dep in version.get("dependencies") or []:
        if dep.get("dependency_type") == "required" and dep.get("project_id"):
            added += install(mods_dir, dep["project_id"], mc_version=mc_version, loader=loader,
                             _seen=seen, _installed=_installed)
    return added


def remove(mods_dir: Path, file: str) -> None:
    if not _safe_name(file) or not (mods_dir / file).is_file():
        raise ValueError(f"Not a mod file: {file!r}")
    (mods_dir / file).unlink()


def update_all(mods_dir: Path, *, mc_version: str, loader: str) -> int:
    count = 0
    for m in list_mods(mods_dir, mc_version=mc_version, loader=loader):
        up = m["update"]
        if not up:
            continue
        new_name = _download({"url": up["file_url"], "filename": up["filename"],
                              "hashes": {"sha1": up["sha1"]} if up["sha1"] else {}}, mods_dir)
        if new_name != m["file"]:
            (mods_dir / m["file"]).unlink(missing_ok=True)
        count += 1
    return count
