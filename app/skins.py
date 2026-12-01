"""Change the signed-in player's Minecraft skin (official API, through the relay)."""
import json
import struct
import uuid

import relay

PROFILE = "https://api.minecraftservices.com/minecraft/profile"
MAX_SKIN_BYTES = 1024 * 1024


def _token() -> str:
    import game
    from portablemc.auth import AuthError, MicrosoftAuthSession
    from portablemc.http import HttpError
    email = game._email()
    db = game._db()
    sess = db.get(email, MicrosoftAuthSession) if email else None
    if sess is None:
        raise ValueError("Sign in first")
    if not sess.validate():
        try:
            sess.refresh()
            db.save()
        except (AuthError, HttpError):
            raise ValueError("Sign-in expired — click Sign in again")
    return sess.access_token


def _call(method: str, url: str, body=None, content_type=None) -> dict:
    headers = {"Authorization": f"Bearer {_token()}", "Accept": "application/json"}
    if content_type:
        headers["Content-Type"] = content_type
    try:
        status, _, data = relay.RELAY.submit(method, url, headers, body)
    except relay.RelayError as e:
        raise ValueError(str(e))
    if not 200 <= status < 300:
        try:
            msg = json.loads(data).get("errorMessage") or json.loads(data).get("error")
        except ValueError:
            msg = None
        raise ValueError(f"Minecraft's skin service said no (HTTP {status}){': ' + msg if msg else ''}")
    try:
        return json.loads(data) if data else {}
    except ValueError:
        return {}


def current() -> dict:
    p = _call("GET", PROFILE)
    active = next((s for s in p.get("skins", []) if s.get("state") == "ACTIVE"), None)
    return {"name": p.get("name"),
            "skin_url": (active or {}).get("url", "").replace("http://", "https://", 1) or None,
            "variant": (active or {}).get("variant", "CLASSIC").lower(),
            "capes": [{"id": c.get("id"), "alias": c.get("alias"), "active": c.get("state") == "ACTIVE",
                       "url": (c.get("url") or "").replace("http://", "https://", 1) or None}
                      for c in p.get("capes", [])]}


def set_cape(cape_id) -> None:
    """Wear one of the account's capes (by id), or none (None)."""
    if cape_id:
        _call("PUT", PROFILE + "/capes/active", json.dumps({"capeId": str(cape_id)}).encode(), "application/json")
    else:
        _call("DELETE", PROFILE + "/capes/active")


def _png_size(png: bytes):
    if not png.startswith(b"\x89PNG\r\n\x1a\n") or png[12:16] != b"IHDR" or len(png) < 24:
        raise ValueError("The skin must be a PNG image")
    return struct.unpack(">II", png[16:24])


def upload(png: bytes, variant: str) -> None:
    if variant not in ("classic", "slim"):
        raise ValueError("Pick the classic (Steve) or slim (Alex) arms")
    if len(png) > MAX_SKIN_BYTES:
        raise ValueError("That image is too large for a skin")
    if _png_size(png) not in ((64, 64), (64, 32)):
        raise ValueError("A skin must be 64×64 (or old-style 64×32) pixels")
    boundary = uuid.uuid4().hex
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"variant\"\r\n\r\n{variant}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"skin.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{boundary}--\r\n".encode()
    _call("POST", PROFILE + "/skins", body, f"multipart/form-data; boundary={boundary}")


def reset() -> None:
    _call("DELETE", PROFILE + "/skins/active")
