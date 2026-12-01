"""Import a CurseForge modpack zip (manifest.json + overrides/) as a new modpack.

CurseForge's own API needs a key, so each file is fetched through the website's
download address, which redirects to CurseForge's file servers; the file name comes from
where the redirect ends. Files are sorted by what's inside them: .jar -> mods, zips with
shaders/ -> shaderpacks, other zips -> resourcepacks (or the data pack folder)."""
import io
import json
import os
import shutil
import uuid
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Optional
from urllib.parse import unquote, urlsplit

import mods
import mrpack
import packs

LOADERS = {"forge": "forge", "neoforge": "neoforge", "fabric": "fabric"}
DOWNLOAD = "https://www.curseforge.com/api/v1/mods/{p}/files/{f}/download"


def is_curseforge(z: zipfile.ZipFile) -> bool:
    if "manifest.json" not in z.namelist():
        return False
    try:
        return json.loads(z.read("manifest.json")).get("manifestType") == "minecraftModpack"
    except ValueError:
        return False


def parse(z: zipfile.ZipFile) -> dict:
    try:
        m = json.loads(z.read("manifest.json"))
    except (KeyError, ValueError):
        raise mods.ModError("That isn't a CurseForge modpack")
    mc = (m.get("minecraft") or {})
    version = mc.get("version")
    ids = [l.get("id", "") for l in mc.get("modLoaders") or []]
    primary = next((l.get("id", "") for l in mc.get("modLoaders") or [] if l.get("primary")), ids[0] if ids else "")
    kind, _, lv = primary.partition("-")
    if kind not in LOADERS:
        raise mods.ModError(f"This modpack uses {kind or 'no loader'}, which MC Helper doesn't support")
    if not version or not lv:
        raise mods.ModError("This modpack doesn't say which Minecraft version or loader it needs")
    files = [f for f in m.get("files") or [] if f.get("required", True)]
    for f in files:
        if not (isinstance(f.get("projectID"), int) and isinstance(f.get("fileID"), int)):
            raise mods.ModError("This modpack's file list is damaged")
    prefix = (m.get("overrides") or "overrides").strip("/") + "/"
    overrides = [n for n in z.namelist() if n.startswith(prefix) and not n.endswith("/")]
    for n in overrides:
        if mrpack._safe_rel(n[len(prefix):]) is None:
            raise mods.ModError(f"This modpack contains an unsafe file path: {n!r}")
    sizes = [z.getinfo(n).file_size for n in overrides]
    if any(s > mrpack.MAX_FILE_BYTES for s in sizes) or sum(sizes) > mrpack.MAX_TOTAL_BYTES:
        raise mods.ModError("This modpack is too large to install")
    return {"name": m.get("name") or "CurseForge modpack", "version": m.get("version"), "mc": version,
            "loader": LOADERS[kind], "loader_version": lv, "files": files, "prefix": prefix, "overrides": overrides}


def folder_for(name: str, data: bytes) -> str:
    """Where a downloaded file belongs, judged by its contents."""
    if name.lower().endswith(".jar"):
        return "mods"
    try:
        names = zipfile.ZipFile(io.BytesIO(data)).namelist()
    except zipfile.BadZipFile:
        return "mods"
    if any(n.startswith("shaders/") for n in names):
        return "shaderpacks"
    if any(n.startswith("data/") for n in names) and not any(n.startswith("assets/") for n in names):
        return mods.NEW_WORLD_FOLDER  # data packs: kept aside to add to a world
    return "resourcepacks"


def _alias(f: dict) -> str:
    return f"curseforge-{f['projectID']}-{f['fileID']}"


def _download(f: dict):
    import store
    kept = store.by_name(_alias(f))  # downloaded before an earlier try was paused or stopped
    if kept:
        data = store.pop_bytes(kept)
        names = [n for n, digests in store._names().items() if kept in digests and not n.startswith("curseforge-")]
        if data is not None:
            return (names[0] if names else f"{f['projectID']}-{f['fileID']}.jar"), data
    url = DOWNLOAD.format(p=f["projectID"], f=f["fileID"])
    try:
        status, headers, data = mods._submit("GET", url, {}, None, timeout=600, meter=mods.relay.CONTENT_METER)
    except mods.relay.RelayError as e:
        raise mods.ModError(str(e))
    if status != 200:
        raise mods.ModError(f"CurseForge download failed (HTTP {status}) for project {f['projectID']}, file {f['fileID']}")
    final = next((v for k, v in (headers or {}).items() if k.lower() == "x-final-url"), "") or ""
    name = os.path.basename(unquote(urlsplit(final).path)) if final else ""
    if not (name and name == os.path.basename(name) and "\\" not in name and name not in (".", "..")
            and os.path.splitext(name)[1].lower() in (".jar", ".zip")):
        name = f"{f['projectID']}-{f['fileID']}.jar"
    return name, data


def install(game_dir: Path, source, progress=None) -> dict:
    """source: a path or bytes of the CurseForge zip. Makes a new pack and returns it."""
    z = zipfile.ZipFile(source if isinstance(source, (str, Path)) else io.BytesIO(source))
    try:
        info = parse(z)
        name = packs._check_name(info["name"])
        root = game_dir / "packs"
        root.mkdir(parents=True, exist_ok=True)
        pack_dir = root / f".installing-{uuid.uuid4().hex[:8]}"
        pack_dir.mkdir()
        try:
            total = len(info["files"])
            got = []  # (path, file) downloaded so far, kept if this stops part-way
            for i, f in enumerate(info["files"], start=1):
                fname, data = _download(f)
                dest = pack_dir / folder_for(fname, data) / fname
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(data)
                got.append((dest, f))
                if progress:
                    progress(f"Downloaded {fname}", i, total)
            for n in info["overrides"]:
                dest = pack_dir.joinpath(*PurePosixPath(n[len(info["prefix"]):]).parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(n) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
            (pack_dir / "mods").mkdir(exist_ok=True)
            folder = packs._unique_folder(game_dir, name)
            packs._write(pack_dir, {"name": name, "mc_version": info["mc"], "loader": info["loader"],
                                    "loader_version": info["loader_version"],
                                    "created": datetime.now().isoformat(timespec="seconds"),
                                    "source": {"curseforge": True, "version": info["version"]}})
            os.rename(pack_dir, root / folder)
        except BaseException:
            _keep(locals().get("got") or [])
            shutil.rmtree(pack_dir, ignore_errors=True)
            raise
    finally:
        z.close()
    return packs.get_pack(game_dir, folder)


def _keep(got) -> None:
    """Stopped part-way: keep what was downloaded so the next try only fetches the rest."""
    import hashlib
    import store
    for path, f in got:
        try:
            store.keep(path, hashlib.sha1(path.read_bytes()).hexdigest(), alias=_alias(f))
        except OSError:
            pass


def install_any(game_dir: Path, source, progress=None) -> dict:
    """A .mrpack or a CurseForge zip, whichever it is."""
    try:
        with zipfile.ZipFile(source if isinstance(source, (str, Path)) else io.BytesIO(source)) as z:
            cf = is_curseforge(z) and "modrinth.index.json" not in z.namelist()
    except (zipfile.BadZipFile, OSError):
        raise mods.ModError("That isn't a valid Modrinth (.mrpack) or CurseForge modpack file")
    if cf:
        return install(game_dir, source, progress)
    return mrpack.install_mrpack_bytes(game_dir, source, progress=progress)
