"""Pasting a Modrinth link (like the CurseForge box)."""
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
from test_mods import FakeModrinth
import mods
import mr_link


class ParseTests(unittest.TestCase):
    def test_kinds_of_link(self):
        self.assertEqual(mr_link.parse("https://modrinth.com/mod/sodium"), ("mod", "sodium", None))
        self.assertEqual(mr_link.parse("  modrinth.com/datapack/terralith/versions "), ("datapack", "terralith", None))
        self.assertEqual(mr_link.parse("https://modrinth.com/modpack/fabulously-optimized/version/6.2.0"),
                         ("modpack", "fabulously-optimized", "6.2.0"))
        self.assertEqual(mr_link.parse("https://www.modrinth.com/project/AANobbMI?x=1"), (None, "AANobbMI", None))
        self.assertEqual(mr_link.parse("https://modrinth.com/shader/complementary-reimagined/gallery")[:2],
                         ("shader", "complementary-reimagined"))

    def test_not_a_link(self):
        for t in ("sodium", "https://www.curseforge.com/minecraft/mc-mods/jei", "https://evilmodrinth.com.example/mod/x",
                  "https://modrinth.com/user/alice"):
            with self.assertRaises(ValueError, msg=t):
                mr_link.parse(t)
        self.assertFalse(mr_link.is_link("sodium"))
        self.assertTrue(mr_link.is_link("https://modrinth.com/mod/sodium"))


class LookupTests(unittest.TestCase):
    def setUp(self):
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"S1")
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"S2", game_versions=("26.3",))
        self.mr.add("fo", "Fabulously Optimized", "fo-1", "fo-1.mrpack", b"F", kind="modpack")
        self.mr.add("terra", "Terralith", "t-1", "terra.zip", b"T", loaders=("datapack",))
        self.mr.add("ess", "EssentialsX", "e-1", "ess.jar", b"E", loaders=("paper", "spigot"))

    def test_project(self):
        r = mr_link.lookup("https://modrinth.com/mod/sodium")
        self.assertEqual((r["project_id"], r["title"], r["kind"], r["version"]), ("sodium", "Sodium", "mod", None))
        self.assertEqual(r["url"], "https://modrinth.com/mod/sodium")
        self.assertIsNone(mr_link.fit_note(r, "1.21.1", "fabric"))
        self.assertIn("NeoForge", mr_link.fit_note(r, "1.21.1", "neoforge"))
        self.assertIn("1.20.1", mr_link.fit_note(r, "1.20.1", "fabric"))

    def test_a_mod_link_to_a_data_pack_is_still_a_data_pack(self):
        self.assertEqual(mr_link.lookup("https://modrinth.com/mod/terra")["kind"], "datapack")
        self.assertEqual(mr_link.lookup("https://modrinth.com/project/fo")["kind"], "modpack")

    def test_version_by_id_or_number(self):
        r = mr_link.lookup("https://modrinth.com/mod/sodium/version/so-2")
        self.assertEqual(r["version"]["id"], "so-2")
        self.assertEqual(r["version"]["size"], 2)
        self.assertIn("This version", mr_link.fit_note(r, "1.21.1", "fabric", of_version=True))
        self.assertIsNone(mr_link.fit_note(r, "1.21.1", "fabric"), "the mod itself has a version that fits")
        self.mr.versions["sodium"][0]["version_number"] = "0.6.0"
        self.assertEqual(mr_link.lookup("https://modrinth.com/mod/sodium/version/0.6.0")["version"]["id"], "so-2")
        with self.assertRaisesRegex(ValueError, "no version"):
            mr_link.lookup("https://modrinth.com/mod/sodium/version/9.9")
        with self.assertRaisesRegex(ValueError, "no version"):
            mr_link.lookup("https://modrinth.com/mod/sodium/version/fo-1")  # another project's version

    def test_unlisted_project_and_unlisted_version(self):
        """Unlisted = hidden from search and the versions list, but Modrinth still answers for its link."""
        import json
        from test_mods import version
        hidden = version("hid-9", "sodium", "sodium-hidden.jar", b"H")
        hidden["version_number"] = "0.9-secret"
        fake = self.mr

        def submit(method, url, headers, body, timeout=120, meter=None):
            if url.endswith("/project/sodium/version/0.9-secret"):
                return 200, {}, json.dumps(hidden).encode()
            return fake(method, url, headers, body, timeout=timeout, meter=meter)
        mods.SUBMIT = submit
        r = mr_link.lookup("https://modrinth.com/mod/sodium/version/0.9-secret")
        self.assertEqual(r["version"]["id"], "hid-9")
        self.assertNotIn("hid-9", [v["id"] for v in fake.versions["sodium"]], "not in the list")

    def test_unknown_and_plugins(self):
        with self.assertRaisesRegex(ValueError, "nothing called"):
            mr_link.lookup("https://modrinth.com/mod/nope")
        with self.assertRaisesRegex(ValueError, "server plugin"):
            mr_link.lookup("https://modrinth.com/plugin/ess")

    def test_route_says_if_installed_and_if_it_fits(self):
        import packs
        import packs_api
        import server
        import mods_api  # noqa: F401  (its routes)
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        p = packs.create_pack(g, "Survival+", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        look = server.API[("GET", "/api/mr/lookup")]
        status, r = look({"link": "https://modrinth.com/mod/sodium/version/so-2"}, {})
        self.assertEqual(status, 200, r)
        self.assertEqual((r["installed"], r["fit_note"], r["pack"]["name"]), (False, None, "Survival+"))
        self.assertIn("26.3", r["version"]["game_versions"])
        self.assertTrue(r["version_fit_note"])
        mods_dir = g / "packs" / p["folder"] / "mods"
        mods_dir.mkdir(exist_ok=True)
        (mods_dir / "sodium-1.jar").write_bytes(b"S1")
        self.assertTrue(look({"link": "https://modrinth.com/mod/sodium"}, {})[1]["installed"])
        status, r = look({"link": "https://modrinth.com/modpack/fo"}, {})
        self.assertEqual((status, r["kind"]), (200, "modpack"))
        status, r = look({"link": "sodium"}, {})
        self.assertEqual(status, 400)
        self.assertIn("isn't a Modrinth link", r["error"])


if __name__ == "__main__":
    unittest.main()
