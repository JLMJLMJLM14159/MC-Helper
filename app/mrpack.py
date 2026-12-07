"""Install a Modrinth modpack (.mrpack) as a new MC Helper modpack.

Format: a zip with modrinth.index.json (files to download, Minecraft + loader versions)
plus overrides/ and client-overrides/ folders copied into the pack."""
import hashlib
import io
import json
import os
import shutil
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Optional
from urllib.parse import urlsplit

import mods
import packs

LOADER_DEPS = {"fabric-loader": "fabric", "neoforge": "neoforge", "forge": "forge"}
OTHER_LOADERS = {"quilt-loader": "Quilt"}
# Modrinth only allows modpack downloads from these hosts.
ALLOWED_HOSTS = {"cdn.modrinth.com", "github.com", "raw.githubusercontent.com", "gitlab.com"}
RESERVED = {"pack.json", "pack.json.part"}  # MC Helper's own files in a pack folder
MAX_FILE_BYTES = 4 * 1024 ** 3      # 4 GB per file
MAX_TOTAL_BYTES = 64 * 1024 ** 3    # 64 GB per modpack


def _safe_rel(path: str) -> Optional[PurePosixPath]:
    """A relative path that stays inside the pack folder, or None."""
    if not path or "\\" in path or ":" in path:
        return None
    p = PurePosixPath(path)
    if p.is_absolute() or any(part in ("..", "") for part in p.parts):
        return None
    if len(p.parts) == 1 and p.parts[0].lower() in RESERVED:
        return None
    return p


def _target(pack_dir: Path, rel: str) -> Path:
    p = _safe_rel(rel)
    if p is None:
        raise mods.ModError(f"This modpack contains an unsafe file path: {rel!r}")
    return pack_dir.joinpath(*p.parts)


def _get(url: str, meter=None) -> bytes:
    if urlsplit(url).hostname not in ALLOWED_HOSTS:
        raise mods.ModError(f"This modpack downloads from a site MC Helper doesn't allow: {urlsplit(url).hostname}")
    try:
        status, _, data = mods._submit("GET", url, {}, None, timeout=600, meter=meter)
    except mods.relay.RelayError as e:
        raise mods.ModError(str(e))
    if status != 200:
        raise mods.ModError(f"Download failed (HTTP {status}): {url}")
    if len(data) > MAX_FILE_BYTES:
        raise mods.ModError(f"A file in this modpack is too large: {url}")
    return data


def _pick_version(project_id: str) -> dict:
    versions = mods._api("GET", f"/project/{project_id}/version")
    usable = [v for v in versions if set(v.get("loaders", [])) & set(LOADER_DEPS.values())]
    if not usable:
        if versions:
            names = ", ".join(sorted({OTHER_LOADERS.get(l + "-loader", l) for v in versions for l in v.get("loaders", [])}))
            raise mods.ModError(f"This modpack uses {names}, which MC Helper doesn't support")
        raise mods.ModError("This modpack has no versions to install")
    releases = [v for v in usable if v.get("version_type", "release") == "release"]
    return (releases or usable)[0]


def install_modpack(game_dir: Path, project_id: str, progress=None, version_id: str = "") -> dict:
    """Install a Modrinth modpack as a new pack: its newest usable version, or `version_id`."""
    if version_id:
        version = mods._api("GET", f"/version/{version_id}")
        if version.get("project_id") not in (project_id, None) and project_id:
            raise mods.ModError("That version belongs to a different modpack")
        if not set(version.get("loaders", [])) & set(LOADER_DEPS.values()):
            raise mods.ModError("That version uses a loader MC Helper doesn't support")
    else:
        version = _pick_version(project_id)
    file = mods._primary_file(version)
    if progress:
        progress("Downloading the modpack file…", 0, 1)
    mods.relay.CONTENT_METER.expect(file.get("size") or 0)  # live MB / % / speed on the bar
    data = _get(file["url"], meter=mods.relay.CONTENT_METER)
    expected = (file.get("hashes") or {}).get("sha1")
    if expected and hashlib.sha1(data).hexdigest() != expected:
        raise mods.ModError("The modpack file was corrupted (hash mismatch)")
    try:
        title = mods._api("GET", f"/project/{project_id}").get("title")
    except mods.ModError:
        title = None
    return install_mrpack_bytes(game_dir, data, title=title, progress=progress,
                                source={"project_id": version.get("project_id") or project_id, "version_id": version["id"],
                                        "version_number": version.get("version_number")})


def parse(data) -> dict:
    """Open and check a .mrpack (bytes, or the path of a file on disk): loader, Minecraft
    version, files to download (paths checked), override entries (paths checked) and size
    limits. Creates nothing."""
    try:
        z = zipfile.ZipFile(data if isinstance(data, (str, Path)) else io.BytesIO(data))
    except (zipfile.BadZipFile, OSError, ValueError):
        raise mods.ModError("That isn't a valid Modrinth modpack file")
    try:
        index = json.loads(z.read("modrinth.index.json"))
    except (zipfile.BadZipFile, KeyError, ValueError):
        z.close()
        raise mods.ModError("That isn't a valid Modrinth modpack file")
    try:
        return _check(z, index)
    except BaseException:
        z.close()
        raise


def _check(z: zipfile.ZipFile, index: dict) -> dict:
    deps = index.get("dependencies", {})
    mc = deps.get("minecraft")
    loader = next((LOADER_DEPS[k] for k in LOADER_DEPS if k in deps), None)
    if loader is None:
        other = next((OTHER_LOADERS[k] for k in OTHER_LOADERS if k in deps), None)
        raise mods.ModError(f"This modpack uses {other or 'a loader'}, which MC Helper doesn't support")
    loader_version = deps[[k for k, v in LOADER_DEPS.items() if v == loader][0]]
    if not mc:
        raise mods.ModError("This modpack doesn't say which Minecraft version it needs")

    files = [f for f in index.get("files", []) if (f.get("env") or {}).get("client") != "unsupported"]
    for f in files:  # check every path before creating anything
        if _safe_rel(f.get("path", "")) is None:
            raise mods.ModError(f"This modpack contains an unsafe file path: {f.get('path')!r}")
    override_names = [n for n in z.namelist()
                      if (n.startswith("overrides/") or n.startswith("client-overrides/")) and not n.endswith("/")]
    for n in override_names:
        if _safe_rel(n.split("/", 1)[1]) is None:
            raise mods.ModError(f"This modpack contains an unsafe file path: {n!r}")
    sizes = [z.getinfo(n).file_size for n in override_names] + [int(f.get("fileSize") or 0) for f in files]
    if any(size > MAX_FILE_BYTES for size in sizes) or sum(sizes) > MAX_TOTAL_BYTES:
        raise mods.ModError("This modpack is too large to install")
    return {"zip": z, "index": index, "mc": mc, "loader": loader, "loader_version": loader_version,
            "files": files, "override_names": override_names}


def fetch_file(f: dict) -> bytes:
    """Download one modpack file (allowed hosts only) and check its hash. Uses a copy
    given back through 'Download elsewhere' when there is one."""
    import store
    cached = store.pop_bytes((f.get("hashes") or {}).get("sha1"))
    if cached is not None:
        mods.relay.CONTENT_METER.finish(f"saved-{id(cached)}", len(cached))  # it's in the total: count it as done
        return cached
    urls = f.get("downloads") or []
    if not urls:
        raise mods.ModError(f"No download for {f['path']}")
    content = _get(urls[0], meter=mods.relay.CONTENT_METER)
    want = (f.get("hashes") or {}).get("sha1")
    if want and hashlib.sha1(content).hexdigest() != want:
        raise mods.ModError(f"Download was corrupted (hash mismatch): {f['path']}")
    return content


def _override_names(parsed: dict):
    """(relative path, zip entry name) for overrides, client-overrides last so they win."""
    for prefix in ("overrides/", "client-overrides/"):
        for n in parsed["override_names"]:
            if n.startswith(prefix):
                yield n[len(prefix):], n


def override_items(parsed: dict):
    """(relative path, content) for overrides, client-overrides last so they win."""
    for rel, n in _override_names(parsed):
        yield rel, parsed["zip"].read(n)


def install_mrpack_bytes(game_dir: Path, data, title: Optional[str] = None, progress=None,
                         source: Optional[dict] = None) -> dict:
    """Install a .mrpack file's contents as a new pack (also used for 'Import .mrpack').

    The pack remembers which files came from the modpack (pack.json "modpack"), so they
    show as locked; `source` is the Modrinth project/version it came from, if any."""
    parsed = parse(data)
    try:
        return _install(game_dir, parsed, title, progress, source)
    finally:
        parsed["zip"].close()


def _install(game_dir: Path, parsed: dict, title, progress, source) -> dict:
    index, mc, loader, loader_version = parsed["index"], parsed["mc"], parsed["loader"], parsed["loader_version"]
    files = parsed["files"]
    name = packs._check_name(title or index.get("name") or "Modpack")
    # Build the pack in a hidden folder; it only appears (renamed, with pack.json)
    # once everything is in place.
    root = game_dir / "packs"
    root.mkdir(parents=True, exist_ok=True)
    pack_dir = root / f".installing-{uuid.uuid4().hex[:8]}"
    pack_dir.mkdir()
    mods.relay.CONTENT_METER.expect(sum(int(f.get("fileSize") or 0) for f in files))
    link_files, link_overrides = {}, {}
    try:
        for i, f in enumerate(files, start=1):
            dest = _target(pack_dir, f["path"])
            content = fetch_file(f)
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
            link_files[_safe_rel(f["path"]).as_posix()] = hashlib.sha1(content).hexdigest()
            if progress:
                progress(f"Downloading {dest.name}", i, len(files))
        for rel, entry in _override_names(parsed):
            dest = _target(pack_dir, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            sha = hashlib.sha1()
            with parsed["zip"].open(entry) as src, open(dest, "wb") as out:
                for chunk in iter(lambda: src.read(1024 * 1024), b""):
                    sha.update(chunk)
                    out.write(chunk)
            link_overrides[_safe_rel(rel).as_posix()] = sha.hexdigest()
        (pack_dir / "mods").mkdir(exist_ok=True)
        folder = packs._unique_folder(game_dir, name)
        src = source or {}
        packs._write(pack_dir, {"name": name, "mc_version": mc, "loader": loader,
                                "loader_version": loader_version,
                                "created": datetime.now().isoformat(timespec="seconds"),
                                "modpack": {"project_id": src.get("project_id"), "version_id": src.get("version_id"),
                                            "version_number": src.get("version_number") or index.get("versionId"),
                                            "title": title or index.get("name") or name,
                                            "files": link_files, "overrides": link_overrides}})
        os.rename(pack_dir, root / folder)
    except BaseException:
        _keep_downloaded(pack_dir, link_files)
        shutil.rmtree(pack_dir, ignore_errors=True)  # brand-new folder, never held user data
        raise
    return packs.get_pack(game_dir, folder)


def _keep_downloaded(pack_dir: Path, link_files: dict) -> None:
    """An install stopped part-way: keep the files already downloaded, so installing
    again only fetches the rest."""
    import store
    kept = 0
    for rel, sha in link_files.items():
        try:
            kept += store.keep(pack_dir.joinpath(*PurePosixPath(rel).parts), sha)
        except OSError:
            pass
    if kept:
        import logbuf
        logbuf.add("helper", f"Kept {kept} downloaded files — installing again only fetches the rest")


# ---------------------------------------------------------------------------
# Export a pack as .mrpack
# ---------------------------------------------------------------------------

EXPORT_FOLDERS = ("mods", "resourcepacks", "shaderpacks", "config")
LOADER_KEYS = {v: k for k, v in LOADER_DEPS.items()}


NEVER_EXPORT = {"pack.json", "pack.json.part"}  # MC Helper's own notes, play time and settings


def _skipped(rel: PurePosixPath, p: Path) -> bool:
    """Files that never go in an export: MC Helper's own, half-written, turned off, links."""
    return (rel.as_posix() in NEVER_EXPORT or p.name.endswith((".part", ".disabled")) or p.is_symlink()
            or any(part.startswith((".installing-", ".updating-")) for part in rel.parts))


def _chosen_path(pack_dir: Path, path: str) -> Optional[Path]:
    """A path picked on the page, if it's really inside the pack."""
    rel = PurePosixPath(str(path or "").replace("\\", "/"))
    if not rel.parts or rel.is_absolute() or any(part in ("..", "") for part in rel.parts):
        raise ValueError(f"Not a file or folder of this modpack: {path!r}")
    p = pack_dir.joinpath(*rel.parts)
    try:
        p.resolve().relative_to(pack_dir.resolve())
    except ValueError:
        raise ValueError(f"Not a file or folder of this modpack: {path!r}")
    return p if p.exists() else None


def _files_under(p: Path) -> list:
    if p.is_file():
        return [p]
    return sorted(q for q in p.rglob("*") if q.is_file())


def export_tree(game_dir: Path, folder: str) -> dict:
    """The modpack folder as the export screen shows it: top-level files and folders, each
    folder with what's directly in it, sizes, and what's ticked (last export's choice, or
    mods/config/resource packs/shaders)."""
    pack_dir = packs.pack_dir(game_dir, folder)
    pack = packs.get_pack(game_dir, folder)
    saved = (packs._read(pack_dir) or {}).get("export") or {}

    def entry(p: Path) -> Optional[dict]:
        rel = PurePosixPath(p.relative_to(pack_dir).as_posix())
        if _skipped(rel, p):
            return None
        files = [q for q in _files_under(p) if not _skipped(PurePosixPath(q.relative_to(pack_dir).as_posix()), q)]
        if p.is_dir() and not files:
            return None  # nothing in it that could be exported
        return {"path": rel.as_posix(), "name": p.name, "dir": p.is_dir(), "files": len(files),
                "size": sum(q.stat().st_size for q in files)}
    top = []
    for p in sorted(pack_dir.iterdir(), key=lambda q: (not q.is_dir(), q.name.lower())):
        e = entry(p)
        if e is None:
            continue
        if e["dir"]:
            e["children"] = [c for c in (entry(q) for q in sorted(p.iterdir(), key=lambda q: (not q.is_dir(), q.name.lower())))
                             if c is not None]
        top.append(e)
    return {"name": saved.get("name") or pack["name"], "version": saved.get("version") or "1.0.0",
            "summary": saved.get("summary") or "", "chosen": list(saved.get("paths") or EXPORT_FOLDERS), "entries": top}


def export_pack(game_dir: Path, folder: str, paths=None, name: Optional[str] = None,
                version: Optional[str] = None, summary: Optional[str] = None) -> bytes:
    """Files Modrinth knows go in the index (downloaded on import); everything else that was
    chosen (`paths`: files and folders inside the pack; default mods, config, resource packs,
    shaders) goes in overrides/. Turned-off mods and MC Helper's own pack.json never do."""
    pack_dir = packs.pack_dir(game_dir, folder)
    pack = packs.get_pack(game_dir, folder)
    candidates, seen = [], set()
    for path in (EXPORT_FOLDERS if paths is None else paths):
        p = _chosen_path(pack_dir, path)
        if p is None:
            continue
        for q in _files_under(p):
            rel = PurePosixPath(q.relative_to(pack_dir).as_posix())
            if q not in seen and not _skipped(rel, q):
                seen.add(q)
                candidates.append(q)
    candidates.sort(key=lambda q: q.relative_to(pack_dir).as_posix())
    hashes = {}
    for p in candidates:
        if p.parent.name in ("mods", "resourcepacks", "shaderpacks") and p.parent.parent == pack_dir:
            hashes[mods._sha1_file(p)] = p
    known = mods._lookup(list(hashes)) if hashes else {}
    files, overrides = [], []
    for p in candidates:
        rel = p.relative_to(pack_dir).as_posix()
        h = next((h for h, q in hashes.items() if q == p), None)
        v = known.get(h) if h else None
        f = next((f for f in (v or {}).get("files", []) if (f.get("hashes") or {}).get("sha1") == h), None)
        if f:
            content = p.read_bytes()
            files.append({"path": rel, "hashes": {"sha1": h, "sha512": hashlib.sha512(content).hexdigest()},
                          "downloads": [f["url"]], "fileSize": len(content)})
        else:
            overrides.append((rel, p))
    deps = {"minecraft": pack["mc_version"]}
    if pack["loader"] in LOADER_KEYS:
        deps[LOADER_KEYS[pack["loader"]]] = pack["loader_version"]
    index = {"formatVersion": 1, "game": "minecraft", "versionId": (version or "").strip()[:64] or "1.0.0",
             "name": (name or "").strip()[:100] or pack["name"], "files": files, "dependencies": deps}
    if (summary or "").strip():
        index["summary"] = summary.strip()[:500]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("modrinth.index.json", json.dumps(index, indent=2))
        for rel, p in overrides:
            z.write(p, f"overrides/{rel}")
    return buf.getvalue()
