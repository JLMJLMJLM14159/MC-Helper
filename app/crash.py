"""Make sense of a Minecraft crash: the report's summary, the error, and which mods it names."""
import re
from pathlib import Path
from typing import Dict, List, Optional

NOT_MODS = {"minecraft", "forge", "neoforge", "fabricloader", "fabric", "java", "mixin", "mixinextras",
            "fml", "javafml", "quilt_loader"}
_MOD_PATTERNS = re.compile(
    r"\(([a-z0-9_\-]+)\), Version"          # Forge/NeoForge "Suspected Mod: Name (modid), Version: x"
    r"|provided by '([a-z0-9_\-]+)'"         # Fabric entrypoint errors
    r"|from mod ([a-z0-9_\-]+)"              # Fabric mixin errors
    r"|TRANSFORMER/([a-z0-9_\-]+)@")         # Forge/NeoForge stack frames


def parse(text: str) -> dict:
    summary = None
    m = re.search(r"^Description: (.+)$", text, re.M)
    if m:
        summary = m.group(1).strip()
    error = None
    for line in text.splitlines():
        line = line.strip()
        if re.match(r"^(Caused by: )?[\w.$]+(Exception|Error)\b", line):
            error = line
            break
    ids: List[str] = []
    for mm in _MOD_PATTERNS.finditer(text):
        mod = next(g for g in mm.groups() if g)
        if mod not in NOT_MODS and mod not in ids:
            ids.append(mod)
    return {"summary": summary, "error": error, "mod_ids": ids}


def match_files(mod_ids: List[str], mods_dir: Path) -> Dict[str, str]:
    """Best guess at which jar in mods/ each mod id belongs to."""
    if not mods_dir.is_dir():
        return {}
    names = sorted(p.name for p in mods_dir.iterdir() if p.is_file() and (p.name.endswith(".jar") or p.name.endswith(".jar.disabled")))
    out = {}
    for mod in mod_ids:
        for n in names:
            first = re.split(r"[-_.+ ]", n.lower(), maxsplit=1)[0]
            if first == mod.lower() or n.lower().startswith(mod.lower() + "-") or n.lower().startswith(mod.lower() + "_"):
                out[mod] = n
                break
    return out


def find_report(work_dir: Path, started: float) -> Optional[Path]:
    d = work_dir / "crash-reports"
    if not d.is_dir():
        return None
    new = [p for p in d.iterdir() if p.is_file() and p.suffix == ".txt" and p.stat().st_mtime >= started]
    return max(new, key=lambda p: p.stat().st_mtime) if new else None
