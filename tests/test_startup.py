"""Start app/server.py exactly like start.bat does and check the real API is wired."""
import http.client
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get(path):
    conn = http.client.HTTPConnection("127.0.0.1", 7878, timeout=5)
    conn.request("GET", path, headers={"X-MC-Helper": "1", "Host": "127.0.0.1:7878"})
    r = conn.getresponse()
    return r.status, r.read()


class StartupTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.proc = subprocess.Popen([sys.executable, str(ROOT / "app" / "server.py"), "--no-browser"],
                                    cwd=str(ROOT), stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for _ in range(50):
            try:
                get("/api/state")
                return
            except OSError:
                time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.proc.kill()
        cls.proc.wait()

    def test_state_includes_game_state(self):
        status, body = get("/api/state")
        self.assertEqual(status, 200)
        state = json.loads(body)
        self.assertIn("busy", state)
        self.assertIn("account", state)

    def test_mod_routes_registered(self):
        status, body = get("/api/installed?kind=mod")
        self.assertNotEqual(status, 404, "content routes must be registered")
        self.assertIn(status, (200, 400))


if __name__ == "__main__":
    unittest.main()
