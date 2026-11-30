import sys
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import logbuf


class LogBufTests(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        logbuf.configure(self.d / "logs" / "mc-helper.log", capacity=5)
        logbuf.clear()

    def test_add_since_and_file(self):
        a = logbuf.add("helper", "Download started")
        logbuf.add("game", "[Render thread/INFO]: Setting user: Steve")
        lines = logbuf.since(0)
        self.assertEqual([(l["source"], l["text"]) for l in lines],
                         [("helper", "Download started"), ("game", "[Render thread/INFO]: Setting user: Steve")])
        self.assertEqual([l["text"] for l in logbuf.since(a)], ["[Render thread/INFO]: Setting user: Steve"])
        text = (self.d / "logs" / "mc-helper.log").read_text(encoding="utf-8")
        self.assertIn("[helper] Download started", text)

    def test_ring_capacity_and_clear(self):
        for i in range(8):
            logbuf.add("helper", f"line {i}")
        self.assertEqual([l["text"] for l in logbuf.since(0)], [f"line {i}" for i in range(3, 8)])
        logbuf.clear()
        self.assertEqual(logbuf.since(0), [])
        self.assertGreater(logbuf.add("helper", "after clear"), 8, "seq keeps rising after clear")


class GameOutputTests(unittest.TestCase):
    def test_log_runner_captures_game_output(self):
        import game
        logbuf.configure(Path(tempfile.mkdtemp()) / "x.log")
        logbuf.clear()
        r = game.LogRunner()
        p = r.process_create([sys.executable, "-c", "print('hello from minecraft'); print('second line')"], Path("."))
        r.process_wait(p)
        texts = [l["text"] for l in logbuf.since(0) if l["source"] == "game"]
        self.assertEqual(texts, ["hello from minecraft", "second line"])


class LogHooksTests(unittest.TestCase):
    def test_task_and_game_errors_are_logged(self):
        import tasks, game
        logbuf.configure(Path(tempfile.mkdtemp()) / "x.log")
        logbuf.clear()
        tasks.start("Installing Sodium…", 1)
        tasks.finish("Modrinth answered HTTP 500")
        game._set(error="Sign-in expired — click Sign in again")
        texts = [l["text"] for l in logbuf.since(0)]
        self.assertTrue(any("Installing Sodium" in t for t in texts))
        self.assertTrue(any("Modrinth answered HTTP 500" in t for t in texts))
        self.assertTrue(any("Sign-in expired" in t for t in texts))
        self.assertTrue(any(l["level"] == "error" for l in logbuf.since(0)))


class LogApiTests(unittest.TestCase):
    def test_log_routes(self):
        import server
        logbuf.configure(Path(tempfile.mkdtemp()) / "x.log")
        logbuf.clear()
        logbuf.add("helper", "hello")
        status, body = server.API[("GET", "/api/log")]({"after": "0"}, {})
        self.assertEqual((status, [l["text"] for l in body["lines"]]), (200, ["hello"]))
        server.API[("POST", "/api/log/clear")]({}, {})
        self.assertEqual(server.API[("GET", "/api/log")]({"after": "0"}, {})[1]["lines"], [])


if __name__ == "__main__":
    unittest.main()
