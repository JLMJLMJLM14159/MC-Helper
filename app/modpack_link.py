"""Packs installed from a modpack remember which files came with it (pack.json "modpack").

Those files are locked (no remove / update / other version — turning off is allowed) until
the pack is unlinked, and "Update modpack" swaps them for a newer modpack version while
keeping what you added and config files you changed."""
import hashlib
import os
import shutil
import uuid
from pathlib import Path, PurePosixPath
from typing import Optional, Set

import logbuf
import mods
import mrpack
import packs


def _read(pack_dir: Path) -> dict:
    data = packs._read(pack_dir)
    if data is None:
        raise ValueError("Not a modpack folder")
    return data


def info(pack_dir: Path) -> Optional[dict]:
    link = (packs._read(pack_dir) or {}).get("modpack")
    if not link:
        return None
    return dict(link, can_update=bool(link.get("project_id")))


def unlink(pack_dir: Path) -> None:
    data = _read(pack_dir)
    data.pop("modpack", None)
    packs._write(pack_dir, data)
    logbuf.add("helper", f"Unlinked {data.get('name')} from its modpack — everything can be changed now")


def _rel(kind: str, loader: str, file: str) -> str:
    folder = "mods" if kind == "mod" else mods._kind_folder(kind, loader)
    name = file[:-len(mods.DISABLED)] if file.endswith(mods.DISABLED) else file
    return f"{folder}/{name}"


# Folders whose files are mods / packs (not settings): files the modpack bundled itself in its
# overrides (often mods that aren't on Modrinth) count as "from the modpack" there too.
CONTENT_DIRS = ("mods/", "resourcepacks/", "shaderpacks/", "config/paxi/datapacks/")


def _content_overrides(link: dict) -> dict:
    return {rel: sha for rel, sha in (link.get("overrides") or {}).items() if rel.startswith(CONTENT_DIRS)}


def is_locked(pack_dir: Path, kind: str, loader: str, file: str) -> bool:
    link = info(pack_dir)
    if not link:
        return False
    rel = _rel(kind, loader, file)
    return rel in (link.get("files") or {}) or rel in _content_overrides(link)


def locked_project_ids(pack_dir: Path) -> Set[str]:
    link = info(pack_dir)
    if not link:
        return set()
    hashes = set((link.get("files") or {}).values()) | set(_content_overrides(link).values())
    if not hashes:
        return set()
    found = mods._lookup(sorted(hashes))
    return {v["project_id"] for v in found.values()}


def _sha1(p: Path) -> Optional[str]:
    return mods._sha1_file(p) if p.is_file() else None


def update(game_dir: Path, folder: str, version_id: str, progress=None) -> dict:
    pack_dir = packs.pack_dir(game_dir, folder)
    data = _read(pack_dir)
    link = data.get("modpack") or {}
    if not link.get("project_id"):
        raise ValueError("This modpack wasn't installed from Modrinth, so it can't be updated")
    v = mods._api("GET", f"/version/{version_id}")
    if v.get("project_id") != link["project_id"]:
        raise ValueError("That version belongs to a different modpack")
    file = mods._primary_file(v)
    blob = mrpack._get(file["url"])
    want = (file.get("hashes") or {}).get("sha1")
    if want and hashlib.sha1(blob).hexdigest() != want:
        raise mods.ModError("The modpack file was corrupted (hash mismatch)")
    parsed = mrpack.parse(blob)

    old_files = dict(link.get("files") or {})
    new_files = {}
    staging = pack_dir / f".updating-{uuid.uuid4().hex[:8]}"
    staging.mkdir()
    try:
        # 1. Download whatever is new or changed into a hidden folder first.
        todo = []
        for f in parsed["files"]:
            rel = mrpack._safe_rel(f["path"]).as_posix()
            sha = (f.get("hashes") or {}).get("sha1")
            current = pack_dir / rel
            if sha and old_files.get(rel) == sha and (_sha1(current) == sha or _sha1(Path(str(current) + mods.DISABLED)) == sha):
                new_files[rel] = sha
                continue
            todo.append((rel, f))
        mods.relay.CONTENT_METER.expect(sum(int(f.get("fileSize") or 0) for _, f in todo))
        for i, (rel, f) in enumerate(todo, start=1):
            content = mrpack.fetch_file(f)
            dest = staging / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(content)
            new_files[rel] = hashlib.sha1(content).hexdigest()
            if progress:
                progress(f"Downloading {dest.name}", i, len(todo))
        # 2. Remove modpack files the new version dropped or changed (on or off).
        for rel in old_files:
            if rel not in new_files or rel in dict(todo):
                for p in (pack_dir / rel, Path(str(pack_dir / rel) + mods.DISABLED)):
                    if p.is_file():
                        p.unlink()
        # 3. Move the new files into place.
        for rel, _f in todo:
            dest = mrpack._target(pack_dir, rel)
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staging / rel, dest)
    except BaseException:
        # Stopped (or failed) part-way: keep what was downloaded, so the next try only fetches the rest.
        import store
        for rel, _f in todo:
            p = staging / rel
            if p.is_file() and new_files.get(rel):
                try:
                    store.keep(p, new_files[rel])
                except OSError:
                    pass
        raise
    finally:
        shutil.rmtree(staging, ignore_errors=True)

    # 4. Files the modpack bundles (configs, and mods that aren't on Modrinth): update the ones
    # you haven't changed and keep yours. A bundled mod you turned off stays off.
    old_over = dict(link.get("overrides") or {})
    new_over = {}
    for rel, content in mrpack.override_items(parsed):
        rel = PurePosixPath(rel).as_posix()
        new_over[rel] = hashlib.sha1(content).hexdigest()
        dest = mrpack._target(pack_dir, rel)
        off = Path(str(dest) + mods.DISABLED)
        if rel.startswith(CONTENT_DIRS) and not dest.exists() and off.is_file():
            dest = off
        current = _sha1(dest)
        if current is not None and current != old_over.get(rel) and current != new_over[rel]:
            logbuf.add("helper", f"Kept your changed {rel} (the modpack update has its own version)")
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
    # Bundled mods the new version dropped go (unless you changed them).
    for rel, sha in old_over.items():
        if rel in new_over or not rel.startswith(CONTENT_DIRS):
            continue
        for p in (mrpack._target(pack_dir, rel), Path(str(mrpack._target(pack_dir, rel)) + mods.DISABLED)):
            if p.is_file() and _sha1(p) == sha:
                p.unlink()

    data = _read(pack_dir)
    data.update(mc_version=parsed["mc"], loader=parsed["loader"], loader_version=parsed["loader_version"])
    data["modpack"] = dict(link, version_id=v["id"], version_number=v.get("version_number"),
                           files=new_files, overrides=new_over)
    packs._write(pack_dir, data)
    logbuf.add("helper", f"Updated {data.get('name')} to modpack version {v.get('version_number')}")
    return packs.get_pack(game_dir, folder)
