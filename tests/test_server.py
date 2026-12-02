import http.client
import json
import threading
import time
import unittest

from helpers import relay
import server


class ServerTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.relay = relay.Relay()
        cls.srv = server.make_server(port=0, relay_obj=cls.relay)
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def req(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        h.update(headers or {})
        conn.request(method, path, body=body, headers=h)
        res = conn.getresponse()
        return res.status, dict(res.getheaders()), res.read()

    def test_index_served(self):
        status, headers, body = self.req("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", body.lower())

    def test_api_requires_header(self):
        status, _, _ = self.req("GET", "/api/state")
        self.assertEqual(status, 403)

    def test_relay_requires_header(self):
        status, _, _ = self.req("GET", "/relay/next")
        self.assertEqual(status, 403)

    def test_foreign_host_rejected(self):
        status, _, _ = self.req("GET", "/api/state", headers={"X-MC-Helper": "1"}, host=f"evil.com:{self.port}")
        self.assertEqual(status, 403)

    def test_localhost_host_allowed(self):
        status, _, _ = self.req("GET", "/api/state", headers={"X-MC-Helper": "1"}, host=f"localhost:{self.port}")
        self.assertEqual(status, 200)

    def test_cors_preflight_not_approved(self):
        status, headers, _ = self.req("OPTIONS", "/api/play", headers={
            "Origin": "https://evil.com", "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "x-mc-helper"})
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        self.assertNotIn("access-control-allow-origin", {k.lower() for k in headers})

    def test_relay_roundtrip_over_http(self):
        result = {}

        self.relay.heartbeat()  # an extension is connected

        def submit():
            result["r"] = self.relay.submit("POST", "https://x.test/a", {"K": "V"}, b"in", timeout=10)

        t = threading.Thread(target=submit)
        t.start()
        status, _, body = self.req("GET", "/relay/next", headers={"X-MC-Helper": "1"})
        self.assertEqual(status, 200)
        job = json.loads(body)
        self.assertEqual(job["url"], "https://x.test/a")
        status, _, _ = self.req("POST", f"/relay/result/{job['id']}", body=b"\x00\x01binary",
                                headers={"X-MC-Helper": "1", "X-Relay-Status": "201",
                                         "X-Relay-Headers": json.dumps({"content-type": "x/y"})})
        self.assertEqual(status, 204)
        t.join(5)
        self.assertEqual(result["r"], (201, {"content-type": "x/y"}, b"\x00\x01binary"))

    def test_relay_error_over_http(self):
        result = {}

        self.relay.heartbeat()  # an extension is connected

        def submit():
            try:
                self.relay.submit("GET", "https://x.test/e", {}, None, timeout=10)
            except relay.RelayError as e:
                result["e"] = str(e)

        t = threading.Thread(target=submit)
        t.start()
        _, _, body = self.req("GET", "/relay/next", headers={"X-MC-Helper": "1"})
        job = json.loads(body)
        self.req("POST", f"/relay/error/{job['id']}", body=b"host not allowed: x.test", headers={"X-MC-Helper": "1"})
        t.join(5)
        self.assertEqual(result["e"], "host not allowed: x.test")

    def test_relay_next_empty_is_204(self):
        server.LONG_POLL_SECONDS = 0.2
        status, _, _ = self.req("GET", "/relay/next", headers={"X-MC-Helper": "1"})
        self.assertEqual(status, 204)

    def test_state_reports_extension(self):
        self.relay.next_job(0)
        status, _, body = self.req("GET", "/api/state", headers={"X-MC-Helper": "1"})
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["extension_connected"])


class ConfigTests(unittest.TestCase):

    def test_defaults_and_save(self):
        import tempfile
        from pathlib import Path
        import config
        p = Path(tempfile.mkdtemp()) / "config.json"
        self.assertEqual(config.load_config(p), {"memory": "4G", "email": None, "pack": None, "mojang_relay": True, "minimize_on_launch": False, "direct": False})
        config.save_config({"memory": "6G", "email": "a@b.c"}, p)
        self.assertEqual(config.load_config(p)["memory"], "6G")


if __name__ == "__main__":
    unittest.main()


class FinalReviewServerTests(ServerTests):

    def test_ping_updates_heartbeat(self):
        self.relay.last_seen = 0
        status, _, _ = self.req("POST", "/relay/ping", body=b"", headers={"X-MC-Helper": "1"})
        self.assertEqual(status, 204)
        self.assertTrue(self.relay.connected())

    def test_index_cannot_be_framed(self):
        _, headers, _ = self.req("GET", "/")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertIn("frame-ancestors 'none'", headers.get("Content-Security-Policy", ""))


class ProgressRouteTests(ServerTests):
    def test_progress_route_updates_meter(self):
        self.relay.heartbeat()
        m = relay.Meter()
        m.begin(100)
        result = {}
        t = threading.Thread(target=lambda: result.update(r=self.relay.submit("GET", "https://x.test/p", {}, None, timeout=10, meter=m)))
        t.start()
        _, _, body = self.req("GET", "/relay/next", headers={"X-MC-Helper": "1"})
        job = json.loads(body)
        status, _, _ = self.req("POST", f"/relay/progress/{job['id']}", body=b"", headers={"X-MC-Helper": "1", "X-Relay-Received": "42"})
        self.assertEqual(status, 204)
        self.assertEqual(m.snapshot()["done"], 42)
        self.req("POST", f"/relay/result/{job['id']}", body=b"x" * 60, headers={"X-MC-Helper": "1", "X-Relay-Status": "200"})
        t.join(5)
        self.assertEqual(m.snapshot()["done"], 60)

    def test_progress_for_a_stopped_download_says_gone(self):
        """After Stop the extension is told 410, so Firefox stops downloading too."""
        self.relay.heartbeat()
        def fetch():
            with relay.lane("content"):
                self._swallow(lambda: self.relay.submit("GET", "https://x.test/p", {}, None, timeout=10))
        t = threading.Thread(target=fetch)
        t.start()
        _, _, body = self.req("GET", "/relay/next", headers={"X-MC-Helper": "1"})
        job = json.loads(body)
        self.relay.cancel("content")
        status, _, _ = self.req("POST", f"/relay/progress/{job['id']}", body=b"", headers={"X-MC-Helper": "1", "X-Relay-Received": "42"})
        self.assertEqual(status, 410)
        t.join(5)
        self.relay.reset_cancel()

    @staticmethod
    def _swallow(fn):
        try:
            fn()
        except Exception:
            pass


class BatchRouteTests(ServerTests):
    def test_next_with_max_returns_job_list_and_parallel_header(self):
        relay.set_parallel(12)
        self.relay.heartbeat()
        out = []
        for i in range(3):
            threading.Thread(target=lambda i=i: out.append(self.relay.submit("GET", f"https://x.test/{i}", {}, None, timeout=10)), daemon=True).start()
        time.sleep(0.3)
        status, headers, body = self.req("GET", "/relay/next?max=8", headers={"X-MC-Helper": "1"})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("X-Relay-Parallel"), "12")
        jobs = json.loads(body)["jobs"]
        self.assertEqual(len(jobs), 3)
        for j in jobs:
            self.req("POST", f"/relay/result/{j['id']}", body=b"ok", headers={"X-MC-Helper": "1", "X-Relay-Status": "200"})
        relay.set_parallel(relay.DEFAULT_PARALLEL)

    def test_parallel_setting_route(self):
        import server
        status, body = server.API[("POST", "/api/settings")]({}, {"parallel": 16})
        self.assertEqual((status, server.API[("GET", "/api/settings")]({}, {})[1]["parallel"]), (200, 16))
        self.assertEqual(server.API[("POST", "/api/settings")]({}, {"parallel": 99})[0], 400)
        server.API[("POST", "/api/settings")]({}, {"parallel": relay.DEFAULT_PARALLEL})

    def test_switch_settings(self):
        import server, config, tempfile
        from pathlib import Path
        from unittest import mock
        with mock.patch.object(config, "CONFIG_FILE", Path(tempfile.mkdtemp()) / "config.json"):
            st = server.API[("GET", "/api/settings")]({}, {})[1]
            self.assertEqual((st["mojang_relay"], st["minimize_on_launch"]), (True, False))  # defaults
            st = server.API[("POST", "/api/settings")]({}, {"mojang_relay": False, "minimize_on_launch": True})[1]
            self.assertEqual((st["mojang_relay"], st["minimize_on_launch"]), (False, True))
            self.assertFalse(config.load_config()["mojang_relay"])
