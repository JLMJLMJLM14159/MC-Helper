"""Modrinth icons kept on disk (game/icon-cache), so lists show them without going through
Firefox again. The page asks /icon?u=<icon address>: a saved icon is sent straight away;
otherwise the browser is sent to the real address (as before) while MC Helper saves a copy
in the background, through the Firefox extension."""
import hashlib
import threading
from pathlib import Path
from typing import Optional
from urllib.parse import urlsplit

import relay

HOSTS = {"cdn.modrinth.com", "textures.minecraft.net"}  # mod icons; skins and capes
MAX_BYTES = 2 * 1024 * 1024
MAX_FETCHING = 3
_dir: list = [None]
_lock = threading.Lock()
_fetching: set = set()


def configure(path: Optional[Path]) -> None:
    _dir[0] = Path(path) if path else None


def _folder() -> Path:
    if _dir[0] is None:
        import config
        _dir[0] = config.GAME_DIR / "icon-cache"
    return _dir[0]


def allowed(url: str) -> bool:
    parts = urlsplit(url or "")
    return parts.scheme == "https" and parts.hostname in HOSTS and len(url) < 1000


def _path(url: str) -> Path:
    return _folder() / hashlib.sha1(url.encode("utf-8")).hexdigest()


def kind_of(data: bytes) -> Optional[str]:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    head = data[:300].lstrip().lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head):
        return "image/svg+xml"
    return None


def get(url: str) -> Optional[bytes]:
    try:
        return _path(url).read_bytes()
    except OSError:
        return None


def fetch_later(url: str) -> None:
    """Save a copy in the background (a few at a time) once Firefox is connected."""
    with _lock:
        if url in _fetching or len(_fetching) >= MAX_FETCHING or not relay.RELAY.connected():
            return
        _fetching.add(url)

    def run():
        try:
            status, _h, data = relay.RELAY.submit("GET", url, {}, None, timeout=60)
            if status == 200 and 0 < len(data) <= MAX_BYTES and kind_of(data):
                p = _path(url)
                p.parent.mkdir(parents=True, exist_ok=True)
                tmp = p.with_suffix(".part")
                tmp.write_bytes(data)
                tmp.replace(p)
                import changes
                changes.note("icons")  # the page reloads icons that hadn't loaded
        except Exception:  # noqa: BLE001  only a speed-up
            pass
        finally:
            with _lock:
                _fetching.discard(url)
    threading.Thread(target=run, daemon=True).start()


def serve(h, url: str) -> None:
    if not allowed(url):
        h._send(404, b"not found", "text/plain")
        return
    data = get(url)
    ctype = kind_of(data) if data else None
    if data and ctype:
        h._send(200, data, ctype, {"Cache-Control": "max-age=604800", "X-Content-Type-Options": "nosniff",
                                   "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"})
        return
    fetch_later(url)
    h._send(302, b"", None, {"Location": url})
