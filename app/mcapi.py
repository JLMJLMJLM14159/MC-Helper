"""Minecraft's own Mojang requests, sent through Firefox (and the VPN) by MC Helper.

The game is started with:
- authlib's session / services hosts pointed at http://127.0.0.1:<port>/mcapi/<token>/...
  (joining servers, profile keys for chat, player lookups), and
- MC Helper as its proxy, so skins and capes (http://textures.minecraft.net/...) are
  relayed too. Anything else the game sends through the proxy goes out directly, as if
  there were no proxy.

<token> is new every time MC Helper starts and only given to the game, so web pages
can't use these routes; requests that come from a browser are refused anyway.
"""
import hmac
import secrets
import select
import socket
import urllib.error
import urllib.request
from urllib.parse import urlsplit

import logbuf
import relay

TOKEN = secrets.token_urlsafe(16)
UPSTREAM = {"session": "https://sessionserver.mojang.com", "services": "https://api.minecraftservices.com"}
TEXTURE_HOSTS = {"textures.minecraft.net"}
FORWARD_HEADERS = {"authorization", "content-type", "accept"}
_noted = set()


def jvm_args(port: int) -> list:
    base = f"http://127.0.0.1:{port}/mcapi/{TOKEN}"
    return [f"-Dminecraft.api.session.host={base}/session", f"-Dminecraft.api.services.host={base}/services"]


def game_args(port: int) -> list:
    return ["--proxyHost", "127.0.0.1", "--proxyPort", str(port)]


def from_browser(h) -> bool:
    return bool(h.headers.get("Origin")) or any(k.lower().startswith("sec-fetch-") for k in h.headers.keys())


def _note(what: str) -> None:
    if what not in _noted:
        _noted.add(what)
        logbuf.add("helper", f"Game: {what} goes through Firefox")


def _relay(h, method: str, url: str, body: bytes) -> None:
    headers = {k: v for k, v in h.headers.items() if k.lower() in FORWARD_HEADERS}
    try:
        status, rh, data = relay.RELAY.submit(method, url, headers, body or None, timeout=60)
    except relay.RelayError as e:
        h._send(502, str(e).encode("utf-8"), "text/plain")
        return
    ctype = next((v for k, v in (rh or {}).items() if k.lower() == "content-type"), None)
    h._send(status, data, ctype)


def handle_api(h, method: str, path: str, query: str, body: bytes) -> None:
    """/mcapi/<token>/<session|services>/<rest> -> the real Mojang service, through Firefox."""
    parts = path.split("/", 4)  # ['', 'mcapi', token, service, rest]
    if (len(parts) < 4 or not hmac.compare_digest(parts[2].encode(), TOKEN.encode())
            or parts[3] not in UPSTREAM or from_browser(h)):
        h._send(403, b"forbidden", "text/plain")
        return
    _note("signing in to servers")
    url = UPSTREAM[parts[3]] + "/" + (parts[4] if len(parts) > 4 else "") + (f"?{query}" if query else "")
    _relay(h, method, url, body)


def handle_proxy(h, method: str, url: str, body: bytes) -> None:
    """A request the game sent to us as its proxy (absolute http:// URL)."""
    if from_browser(h):
        h._send(403, b"forbidden", "text/plain")
        return
    parts = urlsplit(url)
    if parts.hostname in TEXTURE_HOSTS and method == "GET":
        _note("skins and capes")
        _relay(h, "GET", "https://" + parts.netloc + parts.path + (f"?{parts.query}" if parts.query else ""), b"")
        return
    # Anything else: straight out, as if the game had no proxy.
    req = urllib.request.Request(url, body or None, {k: v for k, v in h.headers.items()
                                                     if k.lower() not in ("host", "proxy-connection", "connection")},
                                 method=method)
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=30) as r:
            h._send(r.status, r.read(), r.headers.get("Content-Type"))
    except urllib.error.HTTPError as e:
        h._send(e.code, e.read(), e.headers.get("Content-Type"))
    except OSError as e:
        h._send(502, str(e).encode("utf-8"), "text/plain")


def handle_connect(h) -> None:
    """HTTPS through the game's proxy: a plain tunnel, straight out (as with no proxy)."""
    h.close_connection = True
    host, _, port = h.path.rpartition(":")
    if from_browser(h) or not host or not port.isdigit():
        h._send(403, b"forbidden", "text/plain")
        return
    try:
        upstream = socket.create_connection((host.strip("[]"), int(port)), timeout=15)
    except OSError as e:
        h._send(502, str(e).encode("utf-8"), "text/plain")
        return
    h.send_response(200, "Connection established")
    h.end_headers()
    h.wfile.flush()
    client = h.connection
    try:
        socks = [client, upstream]
        while True:
            ready, _, broken = select.select(socks, [], socks, 120)
            if broken or not ready:
                break
            for s in ready:
                data = s.recv(65536)
                if not data:
                    return
                (upstream if s is client else client).sendall(data)
    except OSError:
        pass
    finally:
        upstream.close()
