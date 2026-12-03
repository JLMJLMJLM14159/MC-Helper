"""Minecraft's own Mojang requests, sent through Firefox (and the VPN) by MC Helper.

The game is started with:
- authlib's hosts pointed at http://127.0.0.1:<port>/mcapi/<token>/... (joining servers,
  profile keys for chat, player lookups). All four are set: older authlib (Minecraft
  1.16-1.19) ignores them unless auth, account and session are all there.
- MC Helper's small SOCKS proxy as the game's proxy (Minecraft's --proxyHost is always a
  SOCKS proxy). It sends:
    * MC Helper's own address back to MC Helper (the /mcapi routes above),
    * skins and capes (http://textures.minecraft.net/...) through Firefox,
    * anything else straight out, as if there were no proxy.
  Minecraft older than 1.16 has Mojang's addresses built in (HTTPS): those go straight out.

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
UPSTREAM = {"session": "https://sessionserver.mojang.com", "services": "https://api.minecraftservices.com",
            "auth": "https://authserver.mojang.com", "account": "https://api.mojang.com"}
TEXTURE_HOSTS = {"textures.minecraft.net"}
FORWARD_HEADERS = {"authorization", "content-type", "accept"}
_noted = set()


def jvm_args(port: int) -> list:
    base = f"http://127.0.0.1:{port}/mcapi/{TOKEN}"
    return [f"-Dminecraft.api.{name}.host={base}/{name}" for name in ("auth", "account", "session", "services")]


def game_args(port: int) -> list:
    """Minecraft's proxy: MC Helper's SOCKS proxy (started on first use); `port` is MC Helper's own."""
    return ["--proxyHost", "127.0.0.1", "--proxyPort", str(socks_port(port))]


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


# ---------------------------------------------------------------------------
# The game's SOCKS proxy
# ---------------------------------------------------------------------------

import socketserver  # noqa: E402
import struct  # noqa: E402
import threading  # noqa: E402

LOCAL_NAMES = {"127.0.0.1", "localhost", "::1"}
_socks = {"server": None, "home": None}
_socks_lock = threading.Lock()


def socks_port(home_port: int) -> int:
    """Start the SOCKS proxy (once) and return its port. `home_port` is MC Helper's web port."""
    with _socks_lock:
        if _socks["server"] is None:
            srv = _SocksServer(("127.0.0.1", 0), _SocksHandler)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            _socks["server"] = srv
        _socks["home"] = home_port
        return _socks["server"].server_address[1]


class _SocksServer(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True


def _exact(sock, n: int) -> bytes:
    data = b""
    while len(data) < n:
        chunk = sock.recv(n - len(data))
        if not chunk:
            raise ConnectionError("closed")
        data += chunk
    return data


def _until_nul(sock, limit: int = 256) -> bytes:
    out = b""
    while True:
        c = _exact(sock, 1)
        if c == b"\0":
            return out
        out += c
        if len(out) > limit:
            raise ConnectionError("too long")


class _SocksHandler(socketserver.BaseRequestHandler):
    def handle(self):
        s = self.request
        s.settimeout(30)
        try:
            version = _exact(s, 1)[0]
            if version == 5:
                host, port = self._hello5(s)
            elif version == 4:
                host, port = self._hello4(s)
            else:
                return
            if host is None:
                return
            self._route(s, version, host, port)
        except (OSError, ConnectionError, ValueError):
            pass
        finally:
            try:
                s.close()
            except OSError:
                pass

    # -- greetings -------------------------------------------------------------
    @staticmethod
    def _hello5(s):
        methods = _exact(s, _exact(s, 1)[0])
        if 0 not in methods:  # "no password" is the only kind spoken here
            s.sendall(b"\x05\xff")
            return None, None
        s.sendall(b"\x05\x00")
        _ver, cmd, _rsv, atyp = _exact(s, 4)
        if atyp == 1:
            host = socket.inet_ntop(socket.AF_INET, _exact(s, 4))
        elif atyp == 3:
            host = _exact(s, _exact(s, 1)[0]).decode("idna")
        elif atyp == 4:
            host = socket.inet_ntop(socket.AF_INET6, _exact(s, 16))
        else:
            s.sendall(b"\x05\x08\x00\x01" + bytes(6))
            return None, None
        port = struct.unpack(">H", _exact(s, 2))[0]
        if cmd != 1:  # only CONNECT
            s.sendall(b"\x05\x07\x00\x01" + bytes(6))
            return None, None
        return host, port

    @staticmethod
    def _hello4(s):
        cmd = _exact(s, 1)[0]
        port = struct.unpack(">H", _exact(s, 2))[0]
        ip = _exact(s, 4)
        _until_nul(s)  # user id
        host = _until_nul(s).decode("idna") if ip[:3] == b"\0\0\0" and ip[3] else socket.inet_ntoa(ip)  # 4a: a name
        if cmd != 1:
            s.sendall(b"\x00\x5b" + bytes(6))
            return None, None
        return host, port

    @staticmethod
    def _answer(s, version: int, ok: bool):
        if version == 5:
            s.sendall((b"\x05\x00" if ok else b"\x05\x05") + b"\x00\x01" + bytes(6))
        else:
            s.sendall((b"\x00\x5a" if ok else b"\x00\x5b") + bytes(6))

    # -- where it goes -----------------------------------------------------------
    def _route(self, s, version, host, port):
        host = host.lower().strip("[]")
        first = b""
        if port == 80 and not (host in LOCAL_NAMES and port == _socks["home"]):
            # Plain web: Java usually sends the address (it looked the name up itself), so
            # read which site the request is for before deciding where it goes.
            self._answer(s, version, True)
            first = _read_head(s)
            site = _host_header(first) or host
            if site in TEXTURE_HOSTS:
                _note("skins and capes")
                _serve_textures(s, site, first)
                return
            try:
                upstream = socket.create_connection((host, port), timeout=15)
                upstream.sendall(first)
            except OSError:
                return
            _pipe(s, upstream)
            return
        if host in LOCAL_NAMES and port == _socks["home"]:
            target = ("127.0.0.1", port)  # MC Helper itself (the /mcapi routes)
        else:
            target = (host, port)  # anything else: straight out
        try:
            upstream = socket.create_connection(target, timeout=15)
        except OSError:
            self._answer(s, version, False)
            return
        self._answer(s, version, True)
        _pipe(s, upstream)


def _pipe(client, upstream) -> None:
    try:
        client.settimeout(None)
        socks = [client, upstream]
        while True:
            ready, _, broken = select.select(socks, [], socks, 300)
            if broken or not ready:
                break
            for x in ready:
                data = x.recv(65536)
                if not data:
                    return
                (upstream if x is client else client).sendall(data)
    except OSError:
        pass
    finally:
        upstream.close()


def _read_head(s) -> bytes:
    """Bytes up to the end of the first request's headers (or whatever came before it closed)."""
    buf = b""
    while b"\r\n\r\n" not in buf and len(buf) <= 65536:
        try:
            chunk = s.recv(65536)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    return buf


def _host_header(head: bytes):
    for line in head.split(b"\r\n\r\n", 1)[0].split(b"\r\n")[1:]:
        name, _sep, value = line.partition(b":")
        if name.strip().lower() == b"host":
            return value.strip().decode("latin-1").lower().rsplit(":", 1)[0] if b"]" not in value else None
    return None


def _serve_textures(s, host: str, buf: bytes = b"") -> None:
    """Plain-HTTP requests for skins/capes, answered through Firefox (keeps the connection open)."""
    while True:
        while b"\r\n\r\n" not in buf:
            try:
                chunk = s.recv(65536)
            except OSError:
                return
            if not chunk:
                return
            buf += chunk
            if len(buf) > 65536:
                return
        head, buf = buf.split(b"\r\n\r\n", 1)
        lines = head.decode("latin-1").split("\r\n")
        try:
            method, target, _http = lines[0].split(" ", 2)
        except ValueError:
            return
        headers = {k.strip().lower(): v.strip() for k, _sep, v in (ln.partition(":") for ln in lines[1:])}
        length = int(headers.get("content-length") or 0)
        while len(buf) < length:
            chunk = s.recv(65536)
            if not chunk:
                return
            buf += chunk
        buf = buf[length:]
        path = urlsplit(target).path if target.startswith("http") else target
        query = urlsplit(target).query if target.startswith("http") else ""
        if method != "GET" or not path.startswith("/"):
            status, ctype, data = 405, "text/plain", b"only GET"
        else:
            url = f"https://{host}{path}" + (f"?{query}" if query else "")
            try:
                status, rh, data = relay.RELAY.submit("GET", url, {}, None, timeout=60)
                ctype = next((v for k, v in (rh or {}).items() if k.lower() == "content-type"), "application/octet-stream")
            except relay.RelayError as e:
                status, ctype, data = 502, "text/plain", str(e).encode("utf-8")
        close = headers.get("connection", "").lower() == "close"
        reason = {200: "OK", 404: "Not Found", 405: "Method Not Allowed", 502: "Bad Gateway"}.get(status, "OK")
        s.sendall(f"HTTP/1.1 {status} {reason}\r\nContent-Type: {ctype}\r\nContent-Length: {len(data)}\r\n"
                  f"Connection: {'close' if close else 'keep-alive'}\r\n\r\n".encode("latin-1") + data)
        if close:
            return
