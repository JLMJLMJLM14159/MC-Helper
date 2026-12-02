"""Import a CurseForge modpack zip (manifest.json + overrides/) as a new modpack.

CurseForge's own API needs a key, so each file is fetched through the website's
download address, which redirects to CurseForge's file servers; the file name comes from
where the redirect ends. Files are sorted by what's inside them: .jar -> mods, zips with
shaders/ -> shaderpacks, other zips -> resourcepacks (or the data pack folder)."""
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
            mods.relay.CONTENT_METER.finish(f"saved-{id(data)}", len(data))  # it's in the total: count it as done
            return (names[0] if names else f"{f['projectID']}-{f['fileID']}.jar"), data
    tried = []
    # 1. Name known (from CFWidget): straight from the file servers, no website, no bot check.
    name = _known_name(f) or (_name_from_cfwidget(f, tried) if _SITE_BLOCKED[0] else None)
    if name:
        got = _from_file_servers(f, name, tried)
        if got:
            return got
    # 2. The CurseForge website's download address (it redirects to a file server).
    if not _SITE_BLOCKED[0]:
        url = DOWNLOAD.format(p=f["projectID"], f=f["fileID"])
        status, headers, data = _get(url)
        final = _final(headers) or url
        if status == 200:
            return _named(f, final), data
        tried.append(_why(final, status, data))
        parts = urlsplit(final)
        if parts.hostname == "www.curseforge.com":
            _SITE_BLOCKED[0] = True  # bot check: skip the website for the rest of this import
            if not name:
                name = _name_from_cfwidget(f, tried)
                if name:
                    got = _from_file_servers(f, name, tried)
                    if got:
                        return got
        elif parts.hostname in CDN_HOSTS:  # the file server said no: try the other one
            for host in CDN_HOSTS:
                if host != parts.hostname:
                    alt = f"https://{host}{parts.path}"
                    status, headers, data = _get(alt)
                    if status == 200:
                        return _named(f, alt), data
                    tried.append(_why(alt, status, data))
    raise FileFailed(f, "; ".join(tried) or "no way to download it")


def _named(f: dict, url: str) -> str:
    name = os.path.basename(unquote(urlsplit(url).path))
    if not (name and name == os.path.basename(name) and "\\" not in name and name not in (".", "..")
            and os.path.splitext(name)[1].lower() in (".jar", ".zip")):
        name = f"{f['projectID']}-{f['fileID']}.jar"
    return name


def _from_file_servers(f: dict, name: str, tried: list):
    fid = int(f["fileID"])
    for host in CDN_HOSTS:
        url = f"https://{host}/files/{fid // 1000}/{fid % 1000}/{quote(name, safe='')}"
        status, _headers, data = _get(url)
        if status == 200:
            return _named(f, url), data
        tried.append(_why(url, status, data))
    return None


def _known_name(f: dict):
    return ((_CFWIDGET.get(int(f["projectID"])) or {}).get(int(f["fileID"])) or {}).get("name")


CDN_HOSTS = ("mediafilez.forgecdn.net", "edge.forgecdn.net")
CFWIDGET = "https://api.cfwidget.com/{p}"
_SITE_BLOCKED = [False]   # www.curseforge.com showed a bot check during this import
_CFWIDGET: dict = {}      # project id -> {file id: file name}


def _widget(pid: int, tried: Optional[list] = None) -> dict:
    """{file id: {"name", "size"}} for one CurseForge project, from CFWidget (remembered)."""
    if pid in _CFWIDGET:
        return _CFWIDGET[pid]
    url = CFWIDGET.format(p=pid)
    try:
        status, _h, data = _get(url, meter=False)
    except mods.ModError as e:
        if tried is not None:
            tried.append(f"api.cfwidget.com: {e}")
        return {}
    if status != 200:
        if tried is not None:
            tried.append(_why(url, status, data))
        return {}
    try:
        files = json.loads(data).get("files") or []
    except ValueError:
        files = []
    _CFWIDGET[pid] = {int(x["id"]): {"name": x.get("name"), "size": int(x.get("filesize") or 0)}
                      for x in files if x.get("id")}
    return _CFWIDGET[pid]


def _name_from_cfwidget(f: dict, tried: list):
    """The file's name from CFWidget (a public service listing every file of a CurseForge
    project), so it can be downloaded from the file servers without the website."""
    info = _widget(int(f["projectID"]), tried).get(int(f["fileID"]))
    if not info or not info.get("name"):
        tried.append("api.cfwidget.com doesn't list that file")
        return None
    return info["name"]


def _prefetch(files: list, progress=None) -> int:
    """Look up every project on CFWidget at once (names and sizes). Returns the total size
    of the files it found, for the progress bar."""
    from concurrent.futures import ThreadPoolExecutor
    pids = sorted({int(f["projectID"]) for f in files} - set(_CFWIDGET))
    lane = mods.relay.current_lane()

    def one(pid):
        with mods.relay.lane(lane):  # a Stop cancels these too
            _widget(pid)
    done = 0
    with ThreadPoolExecutor(max_workers=max(1, min(8, mods.relay.parallel()))) as pool:
        for _ in pool.map(one, pids):
            done += 1
            if progress and (done % 10 == 0 or done == len(pids)):
                progress(f"Getting the file list ({done} of {len(pids)} mods)…", 0, len(files))
    return sum(((_CFWIDGET.get(int(f["projectID"])) or {}).get(int(f["fileID"])) or {}).get("size", 0) for f in files)


class FileFailed(mods.ModError):
    """One file of the modpack couldn't be downloaded."""

    def __init__(self, f: dict, why: str):
        super().__init__(f"CurseForge file {f['fileID']} of project {f['projectID']}: {why}")
        self.f, self.why = f, why


def _get(url: str, meter: bool = True):
    try:
        return mods._submit("GET", url, {}, None, timeout=600, meter=mods.relay.CONTENT_METER if meter else None)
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
            mods.relay.CONTENT_METER.expect(_prefetch(info["files"], progress))  # so the bar shows "x / y MB"
            got = []  # (path, file) downloaded so far, kept if this stops part-way
            link_files, link_overrides = {}, {}  # what came with the modpack (shown as "From the modpack")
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
                link_files[dest.relative_to(pack_dir).as_posix()] = hashlib.sha1(data).hexdigest()
                if progress:
                    progress(f"Downloaded {fname}", i, total)
            for n in info["overrides"]:
                dest = pack_dir.joinpath(*PurePosixPath(n[len(info["prefix"]):]).parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                sha = hashlib.sha1()
                with z.open(n) as src, open(dest, "wb") as out:
                    for chunk in iter(lambda: src.read(1024 * 1024), b""):
                        sha.update(chunk)
                        out.write(chunk)
                link_overrides[n[len(info["prefix"]):]] = sha.hexdigest()
            (pack_dir / "mods").mkdir(exist_ok=True)
            folder = packs._unique_folder(game_dir, name)
            packs._write(pack_dir, {"name": name, "mc_version": info["mc"], "loader": info["loader"],
                                    "loader_version": info["loader_version"],
                                    "created": datetime.now().isoformat(timespec="seconds"),
                                    "source": {"curseforge": True, "version": info["version"]},
                                    # (no project id: it can't be updated, but its files are locked like a Modrinth modpack's)
                                    "modpack": {"project_id": None, "version_id": None, "version_number": info["version"],
                                                "title": info["name"], "files": link_files, "overrides": link_overrides},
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
