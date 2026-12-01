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
        self.assertEqual(mcapi.game_args(7878), ["--proxyHost", "127.0.0.1", "--proxyPort", "7878"])
        self.assertTrue(all(a.startswith("-Dminecraft.api.") and mcapi.TOKEN in a for a in mcapi.jvm_args(7878)))


if __name__ == "__main__":
    unittest.main()
