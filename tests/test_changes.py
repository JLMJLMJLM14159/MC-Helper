"""The 'what happened' list the page checks every second."""
import tempfile
import time
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import changes


def topics_since(n):
    return {t for seq, t in changes.state()["recent"] if seq > n}


def look_now():
    changes._last_check[0] = 0.0  # don't wait the second between two looks
    return changes.state()


class ChangesTests(unittest.TestCase):
    def setUp(self):
        changes.reset()
        self.saved = dict(changes.WATCHES)
        changes.WATCHES.clear()

    def tearDown(self):
        changes.WATCHES.clear()
        changes.WATCHES.update(self.saved)
        changes.reset()

    def test_numbered_list_of_what_happened(self):
        changes.note("queue")
        changes.note("icons", "content")
        s = changes.state()
        self.assertEqual(s["seq"], 3)
        self.assertEqual(s["recent"], [[1, "queue"], [2, "icons"], [3, "content"]])
        self.assertEqual(topics_since(1), {"icons", "content"}, "the page only acts on what's new to it")

    def test_folder_watch_sees_files_added_or_removed_by_hand(self):
        d = Path(tempfile.mkdtemp())
        changes.watch("content", lambda: changes.folder_print(d))
        look_now()
        self.assertEqual(changes.state()["seq"], 0, "the first look is only the starting point")
        (d / "sodium.jar").write_bytes(b"x")
        s = look_now()
        self.assertEqual(s["recent"][-1][1], "content")
        n = s["seq"]
        self.assertEqual(look_now()["seq"], n, "nothing new, nothing noted")
        (d / "sodium.jar").unlink()
        self.assertEqual(topics_since(n) if look_now() else None, {"content"})

    def test_looks_at_most_about_once_a_second(self):
        calls = []
        changes.watch("x", lambda: calls.append(1) or len(calls))
        for _ in range(5):
            changes.state()
        self.assertEqual(len(calls), 1)

    def test_a_broken_watch_doesnt_stop_the_others(self):
        d = Path(tempfile.mkdtemp())
        changes.watch("bad", lambda: 1 / 0)
        changes.watch("content", lambda: changes.folder_print(d))
        look_now()
        (d / "a.zip").write_bytes(b"x")
        self.assertIn("content", {t for _n, t in look_now()["recent"]})

    def test_old_changes_drop_off(self):
        for _ in range(changes.KEEP + 50):
            changes.note("queue")
        s = changes.state()
        self.assertEqual(len(s["recent"]), changes.KEEP)
        self.assertEqual(s["recent"][0][0], 51, "the page sees it missed some and reloads everything")


class ChangesFromTheAppTests(unittest.TestCase):
    """The real watches and notes."""

    def setUp(self):
        changes.reset()

    def test_mod_info_learned_counts_only_when_new(self):
        import infocache
        n = changes.state()["seq"]
        infocache.put_projects([{"id": "zz-test", "title": "Test", "icon_url": None, "loaders": []}])
        self.assertEqual(topics_since(n), {"content"})
        n = changes.state()["seq"]
        infocache.put_projects([{"id": "zz-test", "title": "Test", "icon_url": None, "loaders": []}])
        self.assertEqual(topics_since(n), set(), "same info again: nothing to redraw")

    def test_queue_changes_and_saved_icons_are_noted(self):
        import mods_api
        import iconcache
        n = changes.state()["seq"]
        mods_api.save_queue()
        self.assertIn("queue", topics_since(n))
        n = changes.state()["seq"]
        relay.RELAY.heartbeat()
        url = "https://cdn.modrinth.com/data/zz/icon.png"
        from helpers import FakeWorker
        with FakeWorker({url: (200, b"\x89PNG....")}):
            iconcache.fetch_later(url)
            end = time.time() + 5
            while "icons" not in topics_since(n) and time.time() < end:
                time.sleep(0.02)
        self.assertIn("icons", topics_since(n))
        relay.RELAY.last_seen = 0

    def test_state_route_carries_the_list_and_sees_a_new_mod(self):
        import packs
        import packs_api
        import server
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        look_now()
        n = changes.state()["seq"]
        (g / "packs" / p["folder"] / "mods").mkdir(exist_ok=True)
        (g / "packs" / p["folder"] / "mods" / "lithium.jar").write_bytes(b"L")
        look_now()
        self.assertIn("content", topics_since(n))
        n = changes.state()["seq"]
        packs.create_pack(g, "Q", "1.21.1", "fabric", "x")
        look_now()
        self.assertIn("packs", topics_since(n))
        state = _get_state(server)
        self.assertEqual(state["changes"]["seq"], changes.state()["seq"])
        self.assertIn(["content"], [[t] for _n, t in state["changes"]["recent"]])


def _get_state(server):
    """GET /api/state through the real HTTP handler."""
    import http.client
    import json
    import threading
    srv = server.make_server(port=0, relay_obj=relay.Relay())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        c.request("GET", "/api/state", headers={"X-MC-Helper": "1", "Host": f"127.0.0.1:{port}"})
        return json.loads(c.getresponse().read())
    finally:
        srv.shutdown()


if __name__ == "__main__":
    unittest.main()
