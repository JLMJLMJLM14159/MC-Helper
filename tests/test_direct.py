import http.server
import time
import threading
import unittest

from helpers import relay


class _Site(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path == "/moved":
            self.send_response(302)
            self.send_header("Location", "/file.jar")
            self.end_headers()
            return
        if self.path == "/slow.jar":  # a very slow line: a few bytes now and then
            self.send_response(200)
            self.send_header("Content-Length", "10000000")
            self.end_headers()
            try:
                for _ in range(200):
                    self.wfile.write(b"x" * 20)
                    self.wfile.flush()
                    time.sleep(0.1)
            except OSError:
                pass
            return
        if self.path == "/file.jar":
            body = b"J" * 600_000
            self.send_response(200)
            self.send_header("Content-Type", "application/java-archive")
            self.send_header("X-Agent", self.headers.get("User-Agent", ""))
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_response(404)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"no")

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(n)
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[::-1])


class DirectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Site)
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()

    def setUp(self):
        self.r = relay.Relay()
        self.r.direct = True

    def test_requests_go_straight_out_without_the_extension(self):
        self.assertTrue(self.r.connected(), "no extension needed")
        self.assertFalse(self.r.extension_seen())
        meter = relay.Meter()
        status, headers, body = self.r.submit("GET", self.base + "/moved", {}, None, meter=meter)
        self.assertEqual((status, len(body)), (200, 600_000))
        self.assertEqual(headers["x-final-url"], self.base + "/file.jar", "where the redirect ended")
        self.assertEqual(headers["x-agent"], relay.DIRECT_AGENT)
        self.assertEqual(meter.snapshot()["done"], 600_000)
        self.assertEqual(self.r.submit("POST", self.base + "/echo", {"Content-Type": "text/plain"}, b"abc")[2], b"cba")
        self.assertEqual(self.r.submit("GET", self.base + "/nope", {}, None)[0], 404)

    def test_errors_and_stop(self):
        with self.assertRaisesRegex(relay.RelayError, "Direct connection failed"):
            self.r.submit("GET", "http://127.0.0.1:1/x", {}, None, timeout=5)
        self.r.cancel("content")
        with relay.lane("content"), self.assertRaisesRegex(relay.RelayError, "Stopped"):
            self.r.submit("GET", self.base + "/file.jar", {}, None)
        self.assertEqual(self.r.submit("GET", self.base + "/file.jar", {}, None)[0], 200, "other lanes unaffected")

    def test_stop_answers_at_once_on_a_very_slow_line(self):
        meter = relay.Meter()
        out = {}

        def fetch():
            with relay.lane("content"):
                try:
                    self.r.submit("GET", self.base + "/slow.jar", {}, None, meter=meter)
                except relay.RelayError as e:
                    out["error"] = str(e)
        t = threading.Thread(target=fetch)
        t.start()
        time.sleep(0.6)
        self.assertGreater(meter.snapshot()["done"], 0, "bytes trickling in still show as progress")
        self.r.cancel("content")
        t.join(2)
        self.assertFalse(t.is_alive(), "Stop doesn't wait for a big chunk to fill up")
        self.assertEqual(out.get("error"), "Stopped")

    def test_setting_switches_it(self):
        import config
        import server
        import tempfile
        from pathlib import Path
        from unittest import mock
        with mock.patch.object(config, "CONFIG_FILE", Path(tempfile.mkdtemp()) / "config.json"):
            self.assertFalse(server.API[("GET", "/api/settings")]({}, {})[1]["direct"], "off by default")
            server.API[("POST", "/api/settings")]({}, {"direct": True})
            self.assertTrue(relay.RELAY.direct)
            server.API[("POST", "/api/settings")]({}, {"direct": False})
            self.assertFalse(relay.RELAY.direct)


if __name__ == "__main__":
    unittest.main()
