"""'Download elsewhere': write a curl list for files the helper would otherwise fetch
through Firefox, and report how many of them have been given back."""
import json
import os
from datetime import datetime
from pathlib import Path
from typing import List
from urllib.parse import quote

import store

COMMAND_WINDOWS = "curl.exe --parallel --parallel-max 8 --create-dirs --fail --retry 3 -K mc-download.txt"
COMMAND_OTHER = "curl --parallel --parallel-max 8 --create-dirs --fail --retry 3 -K mc-download.txt"


def _q(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def _output(e: dict) -> str:
    if e.get("sha1"):
        return f"files/{e['sha1']}"
    name = os.path.basename(e.get("name") or "file").replace("/", "_").replace("\\", "_") or "file"
    return f"files/{name}"


def save_plan(plan_dir: Path, title: str, entries: List[dict], about: str = "") -> dict:
    """about: one or two sentences saying what the list covers (and what it doesn't)."""
    plan_dir.mkdir(parents=True, exist_ok=True)
    seen, unique = set(), []
    for e in entries:
        key = e.get("sha1") or e["url"]
        if key not in seen:
            seen.add(key)
            unique.append(e)
    lines = [f"# MC Helper download list: {title}", "# Run in this folder:", f"#   {COMMAND_WINDOWS}",
             "# then copy the 'files' folder into MC Helper's inbox folder.", ""]
    for e in unique:
        url = quote(e["url"], safe=":/?&=%#+@,;~!$'()*")
        lines += [f'url = "{_q(url)}"', f'output = "{_q(_output(e))}"']
    (plan_dir / "mc-download.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    plan = {"title": title, "about": about, "created": datetime.now().isoformat(timespec="seconds"), "entries": unique}
    (plan_dir / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
    return summary(plan_dir)


def _load(plan_dir: Path):
    try:
        return json.loads((plan_dir / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _ready(e: dict) -> bool:
    if e.get("sha1"):
        return store.has(e["sha1"])
    return store.by_name(e.get("name") or "", e.get("size")) is not None


def summary(plan_dir: Path) -> dict:
    plan = _load(plan_dir)
    if not plan:
        return {"exists": False}
    entries = plan["entries"]
    return {"exists": True, "title": plan["title"], "about": plan.get("about") or "", "created": plan["created"], "count": len(entries),
            "size": sum(int(e.get("size") or 0) for e in entries), "command": COMMAND_WINDOWS,
            "command_other": COMMAND_OTHER, "list_path": str(plan_dir / "mc-download.txt")}


def status(plan_dir: Path) -> dict:
    s = summary(plan_dir)
    if not s["exists"]:
        return dict(s, ready=0, missing=[])
    entries = _load(plan_dir)["entries"]
    missing = [e.get("name") or e["url"] for e in entries if not _ready(e)]
    return dict(s, ready=len(entries) - len(missing), missing=missing[:20], missing_count=len(missing))


def list_text(plan_dir: Path) -> str:
    try:
        return (plan_dir / "mc-download.txt").read_text(encoding="utf-8")
    except OSError:
        return ""
