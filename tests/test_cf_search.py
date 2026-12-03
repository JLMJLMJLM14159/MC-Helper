import json
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import cf_search
import mods

FILES = [
    {"id": 300, "name": "jei-1.21.1-neoforge-19.65.jar", "type": "release", "versions": ["NeoForge", "1.21.1"], "uploaded_at": "2026-11-03"},
    {"id": 299, "name": "jei-1.21.1-fabric-19.65-beta.jar", "type": "beta", "versions": ["Fabric", "1.21.1"], "uploaded_at": "2026-11-02"},
    {"id": 298, "name": "jei-1.21.1-fabric-19.64.jar", "type": "release", "versions": ["Fabric", "1.21.1"], "uploaded_at": "2026-11-01", "filesize": 3},
    {"id": 100, "name": "jei-1.20.1-forge-15.jar", "type": "release", "versions": ["Forge", "1.20.1"], "uploaded_at": "2025-01-01"},
]


def fake(calls):
    def submit(method, url, headers, body, timeout=120, meter=None):
        calls.append(url)
        if url in ("https://api.cfwidget.com/minecraft/mc-mods/jei", "https://api.cfwidget.com/238222"):
            return 200, {}, json.dumps({"id": 238222, "title": "JEI", "type": "Mods", "files": FILES,
                                        "urls": {"curseforge": "https://www.curseforge.com/minecraft/mc-mods/jei"}}).encode()
        if url == "https://mediafilez.forgecdn.net/files/0/298/jei-1.21.1-fabric-19.64.jar":
            return 200, {}, b"JEI"
        return 404, {}, b""
    return submit


class CurseForgeSearchTests(unittest.TestCase):
    def tearDown(self):
        mods.SUBMIT = None

    def test_links(self):
        self.assertEqual(cf_search.parse_link("https://www.curseforge.com/minecraft/mc-mods/jei"),
                         {"path": "minecraft/mc-mods/jei", "file_id": None})
        self.assertEqual(cf_search.parse_link("curseforge.com/minecraft/texture-packs/faithful/files/123456")["file_id"], 123456)
        self.assertEqual(cf_search.parse_link("238222"), {"path": "238222", "file_id": None})
        for bad in ("https://modrinth.com/mod/sodium", "https://www.curseforge.com/minecraft"):
            with self.assertRaises(ValueError):
                cf_search.parse_link(bad)

    def test_picks_the_newest_release_that_fits(self):
        calls = []
        mods.SUBMIT = fake(calls)
        info = cf_search.lookup("https://www.curseforge.com/minecraft/mc-mods/jei")
        self.assertEqual(info["kind"], "mod")
        self.assertEqual(cf_search.best_file(info, "mod", "1.21.1", "fabric")["id"], 298, "release over beta, Fabric only")
        self.assertEqual(cf_search.best_file(info, "mod", "1.20.1", "forge")["id"], 100)
        self.assertIsNone(cf_search.best_file(info, "mod", "1.19.2", "fabric"))
        self.assertEqual(cf_search.best_file(dict(info, file_id=300), "mod", "1.21.1", "fabric")["id"], 300, "a file link wins")

    def test_install_job_puts_the_file_in_the_pack(self):
        import packs, packs_api, mods_api, helpers
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        mods_api.RUN = lambda fn: fn()
        helpers.reset_queue()
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        calls = []
        mods.SUBMIT = fake(calls)
        import server
        status, body = server.API[("POST", "/api/cf/install")]({}, {"kind": "mod", "project_id": 238222, "file_id": 298,
                                                                   "name": "jei-1.21.1-fabric-19.64.jar", "title": "JEI"})
        self.assertEqual(status, 200)
        self.assertEqual((g / "packs" / p["folder"] / "mods" / "jei-1.21.1-fabric-19.64.jar").read_bytes(), b"JEI")
        self.assertFalse(any("www.curseforge.com" in u for u in calls), "never the website (no bot check)")
        bad = server.API[("POST", "/api/cf/install")]({}, {"kind": "mod", "project_id": 1, "file_id": 2, "name": "../evil.jar"})
        self.assertIsNotNone(self._task_error(bad))

    def test_install_shows_done_and_total_size(self):
        """The file's size is known up front (from the page, or else CFWidget), so the bar says "x / y MB"."""
        import packs, packs_api, mods_api, helpers, tasks, server
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        helpers.reset_queue()
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        seen = []

        def submit(method, url, headers, body, timeout=120, meter=None):
            if "forgecdn" in url:
                seen.append(tasks.snapshot()["bytes"]["total"])  # what the bar knows while it downloads
            return fake([])(method, url, headers, body, timeout, meter)
        mods.SUBMIT = helpers.metered(submit)
        mods_api.RUN = lambda fn: fn()
        for body in ({"size": 3}, {}):  # from the page, then looked up on CFWidget
            seen.clear()
            import curseforge
            curseforge._CFWIDGET.clear()
            server.API[("POST", "/api/cf/install")]({}, dict({"kind": "mod", "project_id": 238222, "file_id": 298,
                                                               "name": "jei-1.21.1-fabric-19.64.jar", "title": "JEI"}, **body))
            self.assertEqual(seen, [3], body)
            self.assertEqual(tasks.snapshot()["bytes"]["done"], 3)

    def test_datapack_goes_into_the_world_you_pick(self):
        import packs, packs_api, mods_api, helpers, tasks, server
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        mods_api.RUN = lambda fn: fn()
        helpers.reset_queue()
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        d = g / "packs" / p["folder"]
        (d / "saves" / "My World").mkdir(parents=True)
        calls = []
        mods.SUBMIT = fake(calls)
        body = {"kind": "datapack", "project_id": 238222, "file_id": 298, "name": "jei-1.21.1-fabric-19.64.jar",
                "size": 3, "title": "Veins"}
        server.API[("POST", "/api/cf/install")]({}, dict(body, target="world"))
        nw = tasks.snapshot()["needs_world"]
        self.assertEqual(nw["worlds"], ["My World"], "asks which world")
        self.assertEqual(calls, [], "before downloading anything")
        self.assertEqual(nw["again"]["path"], "/api/cf/install")
        server.API[("POST", "/api/cf/install")]({}, dict(nw["again"]["body"], world="My World"))  # the page's answer
        self.assertIsNone(tasks.snapshot()["error"])
        self.assertEqual((d / "saves" / "My World" / "datapacks" / "jei-1.21.1-fabric-19.64.jar").read_bytes(), b"JEI")
        self.assertFalse((d / "mods").exists() and any((d / "mods").iterdir()), "no Paxi")
        self.assertFalse((d / "config" / "paxi").exists())
        server.API[("POST", "/api/cf/install")]({}, body)  # "Use in a new world"
        self.assertTrue((d / mods.NEW_WORLD_FOLDER / "jei-1.21.1-fabric-19.64.jar").is_file())
        server.API[("POST", "/api/cf/install")]({}, dict(body, world="../../evil"))
        self.assertIn("Not a world", tasks.snapshot()["error"] or "")

    def _task_error(self, response):
        import tasks
        return tasks.snapshot()["error"]


if __name__ == "__main__":
    unittest.main()
