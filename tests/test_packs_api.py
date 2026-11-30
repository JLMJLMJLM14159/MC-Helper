import json
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import server
import game
import loaders
import packs
import packs_api


class PacksApiTests(unittest.TestCase):

    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR = self.g
        packs_api.CONFIG_PATH = self.g / "config.json"
        self.orig = loaders.resolve_loader_version
        loaders.resolve_loader_version = lambda loader, mc: {"fabric": "0.16.9", "neoforge": "21.1.268"}.get(loader) if mc == "1.21.1" else None
        game.reset_state()

    def tearDown(self):
        loaders.resolve_loader_version = self.orig

    def call(self, method, path, body=None, query=None):
        return server.API[(method, path)](query or {}, body or {})

    def test_create_selects_and_state_shows_pack(self):
        status, p = self.call("POST", "/api/packs", {"name": "Neo Pack", "mc_version": "1.21.1", "loader": "neoforge"})
        self.assertEqual(status, 200)
        self.assertEqual(p["pack"]["loader_version"], "21.1.268")
        status, listed = self.call("GET", "/api/packs")
        self.assertEqual(listed["selected"], p["pack"]["folder"])
        state = {}
        for provider in server.STATE_PROVIDERS:
            state.update(provider())
        self.assertEqual(state["pack"]["name"], "Neo Pack")

    def test_unavailable_loader_is_400(self):
        status, body = self.call("POST", "/api/packs", {"name": "X", "mc_version": "1.12.2", "loader": "fabric"})
        self.assertEqual(status, 400)
        self.assertEqual(body["error"], "Fabric isn't available for Minecraft 1.12.2")

    def test_select_rename_duplicate(self):
        _, a = self.call("POST", "/api/packs", {"name": "A", "mc_version": "1.21.1", "loader": "fabric"})
        _, b = self.call("POST", "/api/packs", {"name": "B", "mc_version": "1.21.1", "loader": "fabric"})
        self.assertEqual(self.call("POST", "/api/packs/select", {"folder": a["pack"]["folder"]})[0], 200)
        self.assertEqual(self.call("GET", "/api/packs")[1]["selected"], a["pack"]["folder"])
        self.assertEqual(self.call("POST", "/api/packs/rename", {"folder": a["pack"]["folder"], "name": "A2"})[1]["pack"]["name"], "A2")
        status, d = self.call("POST", "/api/packs/duplicate", {"folder": a["pack"]["folder"], "name": "A copy"})
        self.assertEqual(status, 200)
        self.assertEqual(self.call("GET", "/api/packs")[1]["selected"], d["pack"]["folder"])
        self.assertEqual(self.call("POST", "/api/packs/select", {"folder": "../nope"})[0], 400)

    def test_delete_selected_reselects(self):
        _, a = self.call("POST", "/api/packs", {"name": "A", "mc_version": "1.21.1", "loader": "fabric"})
        _, b = self.call("POST", "/api/packs", {"name": "B", "mc_version": "1.21.1", "loader": "fabric"})
        status, res = self.call("POST", "/api/packs/delete", {"folder": b["pack"]["folder"]})
        self.assertEqual(status, 200)
        self.assertEqual(self.call("GET", "/api/packs")[1]["selected"], a["pack"]["folder"])
        self.call("POST", "/api/packs/delete", {"folder": a["pack"]["folder"]})
        listed = self.call("GET", "/api/packs")[1]
        self.assertEqual((listed["packs"], listed["selected"]), ([], None))

    def test_delete_refused_while_playing(self):
        _, a = self.call("POST", "/api/packs", {"name": "A", "mc_version": "1.21.1", "loader": "fabric"})
        game.STATE["busy"] = True
        status, body = self.call("POST", "/api/packs/delete", {"folder": a["pack"]["folder"]})
        self.assertEqual(status, 400)
        self.assertIn("Minecraft", body["error"])

    def test_loaders_and_versions_routes(self):
        relay.RELAY.heartbeat()  # Firefox connected
        status, body = self.call("GET", "/api/loaders", query={"mc": "1.21.1"})
        self.assertEqual(body["loaders"]["neoforge"], "21.1.268")
        orig = loaders.list_releases
        loaders.list_releases = lambda: ["26.3", "1.21.1"]
        try:
            self.assertEqual(self.call("GET", "/api/versions")[1], {"versions": ["26.3", "1.21.1"]})
        finally:
            loaders.list_releases = orig


if __name__ == "__main__":
    unittest.main()


class DisconnectedTests(unittest.TestCase):

    def test_loaders_and_versions_say_extension_not_connected(self):
        import relay as relay_mod
        orig = relay_mod.RELAY.last_seen
        relay_mod.RELAY.last_seen = 0  # Firefox gone
        try:
            for path, query in [("/api/loaders", {"mc": "1.21.1"}), ("/api/versions", {})]:
                status, body = server.API[("GET", path)](query, {})
                self.assertEqual(status, 400, path)
                self.assertIn("extension not connected", body["error"])
        finally:
            relay_mod.RELAY.last_seen = orig

    def test_available_loaders_raises_on_relay_failure(self):
        from portablemc.http import HttpError, HttpResponse
        orig = loaders._get_json

        def boom(url):
            raise HttpError(HttpResponse(None), "GET", url, None)
        loaders._get_json = boom
        try:
            with self.assertRaises(HttpError):
                loaders.available_loaders("1.21.1")
        finally:
            loaders._get_json = orig


class PackInfoTests(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR = self.g
        packs_api.CONFIG_PATH = self.g / "config.json"
        p = packs.create_pack(self.g, "P", "1.21.1", "fabric", "0.16.9")
        packs_api.select(p["folder"])
        self.folder = p["folder"]

    def call(self, method, path, body=None, query=None):
        return server.API[(method, path)](query or {}, body or {})

    def test_settings_and_notes_roundtrip(self):
        status, info = self.call("POST", "/api/pack-info", {"settings": {"memory": "6G", "jvm_args": "-XX:+UseZGC", "width": 1280, "height": 720},
                                                             "notes": "Kitchen sink pack"})
        self.assertEqual(status, 200)
        info = self.call("GET", "/api/pack-info")[1]
        self.assertEqual(info["settings"], {"memory": "6G", "jvm_args": "-XX:+UseZGC", "width": 1280, "height": 720})
        self.assertEqual(info["notes"], "Kitchen sink pack")
        self.assertEqual(info["stats"], {"play_seconds": 0, "last_played": None})

    def test_bad_settings_rejected(self):
        for bad in [{"memory": "lots"}, {"memory": "999999G"}, {"width": 10}, {"jvm_args": "x" * 3000}]:
            status, body = self.call("POST", "/api/pack-info", {"settings": bad})
            self.assertEqual(status, 400, bad)

    def test_icon_png_only(self):
        import base64
        png = b"\\x89PNG\\r\\n\\x1a\\n" + b"x" * 10
        png = bytes(png.decode("unicode_escape"), "latin-1")
        self.assertEqual(self.call("POST", "/api/pack-icon", {"png_b64": base64.b64encode(png).decode()})[0], 200)
        self.assertEqual((self.g / "packs" / self.folder / "icon.png").read_bytes(), png)
        got = self.call("GET", "/api/pack-icon", query={"folder": self.folder})[1]
        self.assertEqual(base64.b64decode(got["png_b64"]), png)
        self.assertEqual(self.call("POST", "/api/pack-icon", {"png_b64": base64.b64encode(b"GIF89a").decode()})[0], 400)
        self.assertEqual(self.call("GET", "/api/pack-icon", query={"folder": "../x"})[0], 400)
