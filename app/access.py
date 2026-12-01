"""Access keys: only people the owner gives a key to can use this copy.

The owner holds a secret (in their user folder, never in the helper folder) and
signs keys with it. This copy holds only the matching public key (app/owner.pub),
which can check keys but not make them. Each key names one Minecraft account ID,
so a key passed on to a friend doesn't work for the friend's account.

No app/owner.pub means access keys aren't set up: everything is unlocked.
This stops casual sharing, not someone who edits the Python code.
"""
import base64
import datetime
import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Optional

import config
import ed25519

PUB_FILE = config.APP_DIR / "owner.pub"
SECRET_NAME = "owner-secret.key"
PREFIX = "MCH1"


def owner_dir() -> Path:
    return Path(os.environ.get("MC_HELPER_OWNER_DIR") or Path.home() / ".mc-helper-owner")


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def norm_uuid(text: str) -> Optional[str]:
    s = re.sub(r"[\s-]", "", str(text or "")).lower()
    return s if re.fullmatch(r"[0-9a-f]{32}", s) else None


def make_key(secret: bytes, uuid: str, name: str = "", expires: Optional[datetime.date] = None) -> str:
    u = norm_uuid(uuid)
    if not u:
        raise ValueError(f"not a Minecraft account ID: {uuid!r}")
    payload = {"u": u, "n": str(name or "")[:16], "e": expires.isoformat() if expires else None}
    body = _b64(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = ed25519.sign(secret, f"{PREFIX}.{body}".encode("ascii"))
    return f"{PREFIX}.{body}.{_b64(sig)}"


def clean_key(key: str) -> str:
    return re.sub(r"\s", "", str(key or ""))


def read_key(key: str) -> dict:
    """The key's contents (not checked). ValueError if it isn't a key at all."""
    parts = clean_key(key).split(".")
    if len(parts) != 3 or parts[0] != PREFIX:
        raise ValueError("That doesn't look like an access key (they start with MCH1.).")
    try:
        payload = json.loads(_unb64(parts[1]))
        _unb64(parts[2])
    except (ValueError, TypeError):
        raise ValueError("That access key is damaged — copy the whole key again.")
    if not isinstance(payload, dict) or not norm_uuid(payload.get("u")):
        raise ValueError("That access key is damaged — copy the whole key again.")
    return payload


@lru_cache(maxsize=32)
def check_key(key: str, pub: bytes, uuid: str, today: str) -> Optional[str]:
    """None if `key` lets account `uuid` in on `today` (YYYY-MM-DD), else the reason why not."""
    try:
        payload = read_key(key)
    except ValueError as e:
        return str(e)
    head, body, sig = clean_key(key).split(".")
    if not ed25519.verify(pub, f"{head}.{body}".encode("ascii"), _unb64(sig)):
        return "That access key wasn't made for this copy of MC Helper."
    if payload["u"] != norm_uuid(uuid):
        who = payload.get("n") or "a different account"
        return f"That access key is for {who}, not the account you're signed in with."
    if payload.get("e") and str(payload["e"]) < today:
        return f"That access key ran out on {payload['e']}. Ask for a new one."
    return None


def load_pub(path: Optional[Path] = None) -> Optional[bytes]:
    try:
        raw = bytes.fromhex((path or PUB_FILE).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None
    return raw if len(raw) == 32 else None


def load_secret(folder: Optional[Path] = None) -> Optional[bytes]:
    try:
        raw = bytes.fromhex(((folder or owner_dir()) / SECRET_NAME).read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None
    return raw if len(raw) == 32 else None


def is_owner(pub: bytes, folder: Optional[Path] = None) -> bool:
    secret = load_secret(folder)
    return secret is not None and ed25519.public_key(secret) == pub


def status(account: Optional[dict], key: Optional[str], pub: Optional[bytes],
           folder: Optional[Path] = None, today: Optional[str] = None) -> dict:
    if pub is None:
        return {"enabled": False, "unlocked": True}
    if is_owner(pub, folder):
        return {"enabled": True, "unlocked": True, "owner": True}
    out = {"enabled": True, "unlocked": False}
    uuid = norm_uuid((account or {}).get("uuid"))
    if not uuid:
        out["reason"] = "Sign in with your Microsoft account first."
        return out
    out["request"] = f"{(account or {}).get('username') or ''} {uuid}".strip()
    if not key:
        out["reason"] = "This copy of MC Helper needs an access key."
        return out
    reason = check_key(clean_key(key), pub, uuid, today or datetime.date.today().isoformat())
    if reason:
        out["reason"] = reason
        return out
    return {"enabled": True, "unlocked": True}
