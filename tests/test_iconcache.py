import http.client
import threading
import time
import unittest

from helpers import FakeWorker, relay
import iconcache
import server

PNG = b"\x89PNG\r\n\x1a\nfakeimage"
URL = "https://cdn.modrinth.com/data/AANobbMI/icon.png"


class IconCacheTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._orig = relay.RELAY
        relay.RELAY = cls.relay = relay.Relay()
        cls.srv = server.make_server(port=0, relay_obj=cls.relay)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        relay.RELAY = cls._orig
        cls.srv.shutdown()

    def get(self, path, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path, headers=dict({"Host": f"127.0.0.1:{self.port}"}, **(headers or {})))
        res = conn.getresponse()
        return res.status, dict(res.getheaders()), res.read()

    def test_first_time_redirects_and_saves_then_served_from_disk(self):
        from urllib.parse import quote
        path = "/icon?u=" + quote(URL, safe="")
        with FakeWorker({URL: (200, PNG)}, self.relay) as w:
            status, headers, _ = self.get(path, {"Sec-Fetch-Site": "same-origin"})
            self.assertEqual((status, headers["Location"]), (302, URL))
            for _ in range(50):
                if iconcache.get(URL):
                    break
                time.sleep(0.05)
        status, headers, body = self.get(path)
        self.assertEqual((status, headers["Content-Type"], body), (200, "image/png", PNG))
        self.assertEqual(len(w.seen), 1)

    def test_refuses_other_sites_and_foreign_pages(self):
        self.assertEqual(self.get("/icon?u=https%3A%2F%2Fevil.example%2Fx.png")[0], 404)
        self.assertEqual(self.get("/icon?u=" + URL, {"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.get("/icon?u=" + URL, {"Host": "evil.example"})[0], 403)

    def test_only_images_are_kept(self):
        self.assertIsNone(iconcache.kind_of(b"<html><script>"))
        self.assertEqual(iconcache.kind_of(b"<svg xmlns='x'>"), "image/svg+xml")


if __name__ == "__main__":
    unittest.main()
