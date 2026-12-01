"""Update MC Helper from a new mc-helper.zip, keeping everything that's yours.

Only MC Helper's own files are replaced (start.bat, owner-tools.bat, README.txt, app/,
extension/). Your modpacks, worlds, settings, sign-in, downloads, logs, Python folder
and access-key lock (app/owner.pub) are never touched."""
import os
import shutil
import uuid
import zipfile
from pathlib import Path, PurePosixPath
from typing import List

UPDATABLE_FILES = {"start.bat", "owner-tools.bat", "README.txt"}
UPDATABLE_DIRS = {"app", "extension"}
KEEP = {"app/owner.pub"}  # the owner's lock stays as it is


def _prefix(names: List[str]) -> str:
    """The folder inside the zip that holds MC Helper ("mc-helper/" or "")."""
    for n in names:
        if n.endswith("app/server.py"):
            prefix = n[:-len("app/server.py")]
            if prefix.count("/") <= 1:
                return prefix
    raise ValueError("That isn't an MC Helper zip (no app/server.py inside)")


def plan(zip_path: Path) -> List[tuple]:
    """(name in zip, relative target) for every file the update would write."""
    with zipfile.ZipFile(zip_path) as z:
        names = [n for n in z.namelist() if not n.endswith("/")]
        prefix = _prefix(names)
        out = []
        for n in names:
            if not n.startswith(prefix):
                continue
            rel = n[len(prefix):]
            p = PurePosixPath(rel)
            if p.is_absolute() or ".." in p.parts or "\\" in rel or ":" in rel:
                raise ValueError("That zip contains an unsafe path")
            if rel in KEEP or "__pycache__" in p.parts:
                continue
            if rel in UPDATABLE_FILES or (len(p.parts) > 1 and p.parts[0] in UPDATABLE_DIRS):
                out.append((n, rel))
        return out


def apply(zip_path: Path, root: Path) -> int:
    """Copy the new files in. Everything is unpacked first, then moved into place."""
    items = plan(zip_path)
    if not items:
        raise ValueError("That zip has no MC Helper files in it")
    stage = root / f".update-{uuid.uuid4().hex[:8]}"
    try:
        with zipfile.ZipFile(zip_path) as z:
            for name, rel in items:
                dest = stage.joinpath(*PurePosixPath(rel).parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
        for _name, rel in items:
            target = root.joinpath(*PurePosixPath(rel).parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            os.replace(stage.joinpath(*PurePosixPath(rel).parts), target)
    finally:
        shutil.rmtree(stage, ignore_errors=True)
    return len(items)
