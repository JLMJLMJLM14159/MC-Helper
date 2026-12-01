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
from urllib.parse import quote, unquote, urlsplit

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
    tried = []
    if not _SITE_BLOCKED[0]:
        url = DOWNLOAD.format(p=f["projectID"], f=f["fileID"])
        status, headers, data = _get(url)
        final = _final(headers) or url
    else:
        status, final, data = 0, "", b""  # the website turned us away earlier: go straight to the file servers
    if status != 200 and (_SITE_BLOCKED[0] or urlsplit(final).hostname == "www.curseforge.com"):
        if status:
            tried.append(_why(final, status, data))
            _SITE_BLOCKED[0] = True
        # Ask CFWidget for the file's name, then fetch it straight from the file servers.
        name = _name_from_cfwidget(f, tried)
        if name:
            fid = int(f["fileID"])
            for host in CDN_HOSTS:
                final = f"https://{host}/files/{fid // 1000}/{fid % 1000}/{quote(name, safe='')}"
                status, headers, data = _get(final)
                if status == 200:
                    break
                tried.append(_why(final, status, data))
    elif status != 200:
        tried.append(_why(final, status, data))
        # The file server said no: CurseForge keeps the same file on two servers, try the other.
        parts = urlsplit(final)
        if parts.hostname in CDN_HOSTS:
            for host in CDN_HOSTS:
                if host == parts.hostname:
                    continue
                alt = f"https://{host}{parts.path}"
                status, headers, data = _get(alt)
                if status == 200:
                    final = alt
                    break
                tried.append(_why(alt, status, data))
    if status != 200:
        raise FileFailed(f, "; ".join(tried))
    name = os.path.basename(unquote(urlsplit(final).path))
    if not (name and name == os.path.basename(name) and "\\" not in name and name not in (".", "..")
            and os.path.splitext(name)[1].lower() in (".jar", ".zip")):
        name = f"{f['projectID']}-{f['fileID']}.jar"
    return name, data


CDN_HOSTS = ("mediafilez.forgecdn.net", "edge.forgecdn.net")
CFWIDGET = "https://api.cfwidget.com/{p}"
_SITE_BLOCKED = [False]   # www.curseforge.com showed a bot check during this import
_CFWIDGET: dict = {}      # project id -> {file id: file name}


def _name_from_cfwidget(f: dict, tried: list):
    """The file's name from CFWidget (a public service listing every file of a CurseForge
    project), so it can be downloaded from the file servers without the website."""
    pid = int(f["projectID"])
    if pid not in _CFWIDGET:
        try:
            status, _h, data = _get(CFWIDGET.format(p=pid))
        except mods.ModError as e:
            tried.append(f"api.cfwidget.com: {e}")
            return None
        if status != 200:
            tried.append(_why(CFWIDGET.format(p=pid), status, data))
            return None
        try:
            files = json.loads(data).get("files") or []
        except ValueError:
            files = []
        _CFWIDGET[pid] = {int(x["id"]): x.get("name") for x in files if x.get("id")}
    name = _CFWIDGET[pid].get(int(f["fileID"]))
    if not name:
        tried.append("api.cfwidget.com doesn't list that file")
    return name


class FileFailed(mods.ModError):
    """One file of the modpack couldn't be downloaded."""

    def __init__(self, f: dict, why: str):
        super().__init__(f"CurseForge file {f['fileID']} of project {f['projectID']}: {why}")
        self.f, self.why = f, why


def _get(url: str):
    try:
        return mods._submit("GET", url, {}, None, timeout=600, meter=mods.relay.CONTENT_METER)
    except mods.relay.RelayError as e:
        raise mods.ModError(str(e))


def _final(headers) -> str:
    return next((v for k, v in (headers or {}).items() if k.lower() == "x-final-url"), "") or ""


def _why(url: str, status: int, data: bytes) -> str:
    head = (data or b"")[:6000].lower()
    bot = any(m in head for m in (b"just a moment", b"cf-chl", b"attention required", b"challenge-platform"))
    host = urlsplit(url).hostname or "CurseForge"
    return f"{host} said HTTP {status}" + (" (a bot check — CurseForge blocks some VPN addresses)" if bot else "")


def install(game_dir: Path, source, progress=None) -> dict:
    """source: a path or bytes of the CurseForge zip. Makes a new pack and returns it."""
    z = zipfile.ZipFile(source if isinstance(source, (str, Path)) else io.BytesIO(source))
    _SITE_BLOCKED[0] = False  # try the website again for each import
    _CFWIDGET.clear()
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
            missing = []  # files CurseForge wouldn't give us: the rest of the pack is still made
            for i, f in enumerate(info["files"], start=1):
                try:
                    fname, data = _download(f)
                except FileFailed as e:
                    missing.append({"project": f["projectID"], "file": f["fileID"], "why": e.why})
                    if progress:
                        progress(f"Couldn't download file {f['fileID']} — carrying on", i, total)
                    continue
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
                                    "source": {"curseforge": True, "version": info["version"]},
                                    **({"curseforge_missing": missing} if missing else {})})
            if missing and len(missing) == total and total:
                raise mods.ModError("CurseForge wouldn't give any of this modpack's files: " + missing[0]["why"])
            os.rename(pack_dir, root / folder)
        except BaseException:
            _keep(locals().get("got") or [])
            shutil.rmtree(pack_dir, ignore_errors=True)
            raise
    finally:
        z.close()
    pack = packs.get_pack(game_dir, folder)
    if missing:
        pack = dict(pack, missing=missing)
    return pack


def missing_message(pack: dict) -> str:
    """What to tell the user about files that couldn't be downloaded."""
    miss = pack.get("missing") or []
    lines = [f"Imported {pack['name']}, but {len(miss)} file{'s' if len(miss) != 1 else ''} couldn't be downloaded "
             f"from CurseForge ({miss[0]['why']}). Get {'them' if len(miss) != 1 else 'it'} from CurseForge yourself "
             f"and put {'them' if len(miss) != 1 else 'it'} in the modpack's folder (Pack tab → Open modpack folder; .jar files go in mods): "]
    lines += [f"https://www.curseforge.com/projects/{m['project']} (file {m['file']})" for m in miss[:10]]
    if len(miss) > 10:
        lines.append(f"…and {len(miss) - 10} more (listed in pack.json, curseforge_missing)")
    return " ".join(lines)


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
