"""Update MC Helper straight from its GitHub repository.

The repository is public, so no GitHub token is needed (or sent). A token saved by an
older version (while the repository was private) is deleted: see forget_token().
The installed version is the commit it came from, kept in app/VERSION."""
import json
import tempfile
from pathlib import Path
from typing import Optional

import config
import relay

REPO = "JLMJLMJLM14159/MC-Helper"
BRANCH = "main"
API = "https://api.github.com/repos/{repo}"
VERSION_FILE = config.APP_DIR / "VERSION"


def repo() -> str:
    return config.load_config().get("update_repo") or REPO


def _headers() -> dict:
    return {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def forget_token() -> bool:
    """Delete the GitHub token an older version kept in config.json (not needed any more)."""
    cfg = config.load_config()
    if "github_token" not in cfg:
        return False
    del cfg["github_token"]
    config.save_config(cfg)
    return True


def _call(url: str, timeout: float = 60):
    try:
        return relay.RELAY.submit("GET", url, _headers(), None, timeout=timeout)
    except relay.RelayError as e:
        raise ValueError(f"Couldn't reach GitHub: {e}")


def _refused(status: int) -> str:
    if status in (401, 403, 404):
        return ("GitHub won't give out the repository — is it still public? "
                "(\"or from a zip…\" works either way.)")
    return f"GitHub answered HTTP {status}"


def current() -> Optional[str]:
    try:
        return VERSION_FILE.read_text(encoding="ascii").strip() or None
    except OSError:
        return None


def check() -> dict:
    """The newest commit on GitHub, and whether this copy already has it."""
    status, _h, data = _call(f"{API.format(repo=repo())}/commits/{BRANCH}")
    if status != 200:
        return {"error": _refused(status), "private": status in (401, 403, 404)}
    c = json.loads(data)
    sha = c.get("sha") or ""
    info = c.get("commit") or {}
    mine = current()
    return {"latest": {"sha": sha, "short": sha[:7], "message": (info.get("message") or "").split("\n")[0][:200],
                       "date": (info.get("committer") or {}).get("date")},
            "current": mine, "up_to_date": bool(mine) and mine == sha}


def download_and_apply(root: Path) -> dict:
    """Download the repository at the newest commit and copy MC Helper's files in."""
    import updater
    latest = check()
    if latest.get("error"):
        raise ValueError(latest["error"])
    sha = latest["latest"]["sha"]
    status, _h, data = _call(f"{API.format(repo=repo())}/zipball/{sha}", timeout=600)
    if status != 200:
        raise ValueError(_refused(status))
    with tempfile.TemporaryDirectory() as tmp:
        z = Path(tmp) / "mc-helper.zip"
        z.write_bytes(data)
        count = updater.apply(z, root)
    (root / "app" / "VERSION").write_text(sha + "\n", encoding="ascii")
    return {"updated": count, "version": sha[:7], "message": latest["latest"]["message"]}
