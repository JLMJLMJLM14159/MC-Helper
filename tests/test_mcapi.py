import http.client
import threading
import unittest

from helpers import FakeWorker, relay
import mcapi
import server


class McApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.relay = relay.Relay()
        cls.srv = server.make_server(port=0, relay_obj=cls.relay)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls._orig = relay.RELAY
        relay.RELAY = cls.relay  # mcapi relays through the module-level RELAY

    @classmethod
    def tearDownClass(cls):
        relay.RELAY = cls._orig
        cls.srv.shutdown()

    def req(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body=body, headers=dict({"Host": f"127.0.0.1:{self.port}"}, **(headers or {})))
        res = conn.getresponse()
        return res.status, res.read()

    def test_session_and_services_go_through_firefox(self):
        routes = {"https://sessionserver.mojang.com/session/minecraft/profile/abc?unsigned=false": (200, b'{"id":"abc"}'),
                  "https://sessionserver.mojang.com/session/minecraft/join": (204, b""),
                  "https://api.minecraftservices.com/player/certificates": (200, b"{}")}
        with FakeWorker(routes, self.relay) as w:
            base = f"/mcapi/{mcapi.TOKEN}"
            self.assertEqual(self.req("GET", f"{base}/session/session/minecraft/profile/abc?unsigned=false"), (200, b'{"id":"abc"}'))
            self.assertEqual(self.req("POST", f"{base}/session/session/minecraft/join", b"{}",
                                      {"Content-Type": "application/json"})[0], 204)
            self.assertEqual(self.req("POST", f"{base}/services/player/certificates", b"",
                                      {"Authorization": "Bearer t"})[0], 200)
        self.assertEqual(len(w.seen), 3)

    def test_wrong_token_or_browser_refused(self):
        self.assertEqual(self.req("GET", "/mcapi/nope/session/x")[0], 403)
        self.assertEqual(self.req("GET", f"/mcapi/{mcapi.TOKEN}/other/x")[0], 403)
        self.assertEqual(self.req("GET", f"/mcapi/{mcapi.TOKEN}/session/x", headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.req("GET", f"/mcapi/{mcapi.TOKEN}/session/x", headers={"Sec-Fetch-Mode": "no-cors"})[0], 403)

    def test_skins_through_the_proxy(self):
        routes = {"https://textures.minecraft.net/texture/abc": (200, b"\x89PNG")}
        with FakeWorker(routes, self.relay):
            conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
            conn.request("GET", "http://textures.minecraft.net/texture/abc", headers={"Host": "textures.minecraft.net"})
            res = conn.getresponse()
            self.assertEqual((res.status, res.read()), (200, b"\x89PNG"))

    def test_own_address_through_the_proxy_is_handled_normally(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", f"http://127.0.0.1:{self.port}/mcapi/nope/session/x", headers={"Host": f"127.0.0.1:{self.port}"})
        self.assertEqual(conn.getresponse().status, 403)

    def test_launch_arguments(self):
        args = mcapi.game_args(self.port)
        self.assertEqual(args[:3], ["--proxyHost", "127.0.0.1", "--proxyPort"])
        self.assertEqual(int(args[3]), mcapi.socks_port(self.port), "the game's proxy is MC Helper's SOCKS proxy")
        self.assertNotEqual(int(args[3]), self.port)
        jvm = mcapi.jvm_args(7878)
        self.assertTrue(all(a.startswith("-Dminecraft.api.") and mcapi.TOKEN in a for a in jvm))
        # older authlib (1.16-1.19) only uses them when auth, account and session are all set
        self.assertEqual(sorted(a.split("=")[0] for a in jvm), ["-Dminecraft.api.account.host", "-Dminecraft.api.auth.host",
                                                                "-Dminecraft.api.services.host", "-Dminecraft.api.session.host"])


class SocksProxyTests(unittest.TestCase):
    """Minecraft's --proxyHost is a SOCKS proxy: what the game sends through it."""

    @classmethod
    def setUpClass(cls):
        cls.relay = relay.Relay()
        cls.srv = server.make_server(port=0, relay_obj=cls.relay)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        cls._orig = relay.RELAY
        relay.RELAY = cls.relay
        cls.socks = mcapi.socks_port(cls.port)
        # a plain site somewhere else (stands in for anything that isn't Mojang)
        import http.server

        class Site(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = f"direct {self.path} host={self.headers.get('Host')}".encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        cls.site = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Site)
        threading.Thread(target=cls.site.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        relay.RELAY = cls._orig
        cls.srv.shutdown()
        cls.site.shutdown()

    def connect5(self, host, port, by_name=True):
        import socket
        import struct
        s = socket.create_connection(("127.0.0.1", self.socks), timeout=10)
        s.sendall(b"\x05\x01\x00")
        self.assertEqual(s.recv(2), b"\x05\x00")
        if by_name:
            name = host.encode()
            s.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name + struct.pack(">H", port))
        else:
            s.sendall(b"\x05\x01\x00\x01" + socket.inet_aton(host) + struct.pack(">H", port))
        reply = s.recv(10)
        return s, reply[1]

    def connect4a(self, host, port):
        import socket
        import struct
        s = socket.create_connection(("127.0.0.1", self.socks), timeout=10)
        s.sendall(b"\x04\x01" + struct.pack(">H", port) + b"\x00\x00\x00\x01" + b"mc\x00" + host.encode() + b"\x00")
        reply = s.recv(8)
        return s, reply[1]

    @staticmethod
    def http(s, path, host, close=True):
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\n{'Connection: close' + chr(13) + chr(10) if close else ''}\r\n".encode())
        data = b""
        while True:
            chunk = s.recv(65536)
            if not chunk:
                break
            data += chunk
            if not close and b"\r\n\r\n" in data:
                head, body = data.split(b"\r\n\r\n", 1)
                n = int([l for l in head.split(b"\r\n") if l.lower().startswith(b"content-length")][0].split(b":")[1])
                if len(body) >= n:
                    break
        return data

    def test_skins_by_name_go_through_firefox(self):
        """Your network can't look up Mojang's names: Java sends the name, and it goes through Firefox."""
        routes = {"https://textures.minecraft.net/texture/abc": (200, b"\x89PNG-abc"),
                  "https://textures.minecraft.net/texture/def": (200, b"\x89PNG-def")}
        with FakeWorker(routes, self.relay) as w:
            s, code = self.connect5("textures.minecraft.net", 80)
            self.assertEqual(code, 0)
            first = self.http(s, "/texture/abc", "textures.minecraft.net", close=False)
            self.assertIn(b"200 OK", first)
            self.assertTrue(first.endswith(b"\x89PNG-abc"))
            second = self.http(s, "/texture/def", "textures.minecraft.net")  # the same connection again
            self.assertTrue(second.endswith(b"\x89PNG-def"))
            s.close()
        self.assertEqual([j["url"] for j in w.seen], list(routes))

    def test_skins_by_address_are_recognised_by_their_host_line(self):
        """Java looked the name up itself and sends only the address: the Host line says it's a skin."""
        routes = {"https://textures.minecraft.net/texture/xyz": (200, b"\x89PNG")}
        with FakeWorker(routes, self.relay) as w:
            s, code = self.connect5("104.18.0.1", 80, by_name=False)
            self.assertEqual(code, 0)
            self.assertTrue(self.http(s, "/texture/xyz", "textures.minecraft.net").endswith(b"\x89PNG"))
            s.close()
        self.assertEqual(len(w.seen), 1)

    def test_mc_helpers_own_address_reaches_the_mcapi_routes(self):
        routes = {"https://sessionserver.mojang.com/session/minecraft/join": (204, b"")}
        with FakeWorker(routes, self.relay) as w:
            s, code = self.connect5("127.0.0.1", self.port, by_name=False)
            self.assertEqual(code, 0)
            body = b"{}"
            s.sendall((f"POST /mcapi/{mcapi.TOKEN}/session/session/minecraft/join HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                       f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n").encode() + body)
            data = b""
            while chunk := s.recv(65536):
                data += chunk
            self.assertIn(b" 204 ", data.split(b"\r\n")[0])
        self.assertEqual(len(w.seen), 1)

    def test_everything_else_goes_straight_out(self):
        with FakeWorker({}, self.relay) as w:
            s, code = self.connect5("127.0.0.1", self.site.server_address[1], by_name=False)
            self.assertEqual(code, 0)
            self.assertIn(b"direct /hello host=example.org", self.http(s, "/hello", "example.org"))
            s.close()
            s, code = self.connect4a("localhost", self.site.server_address[1])  # SOCKS4a works too
            self.assertEqual(code, 0x5a)
            self.assertIn(b"direct /four", self.http(s, "/four", "localhost"))
            s.close()
        self.assertEqual(w.seen, [], "nothing else went through Firefox")

    def test_unreachable_is_reported(self):
        s, code = self.connect5("127.0.0.1", 1, by_name=False)
        self.assertNotEqual(code, 0)
        s.close()


if __name__ == "__main__":
    unittest.main()
