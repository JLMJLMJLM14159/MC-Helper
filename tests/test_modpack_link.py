import json
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
from test_mods import FakeModrinth
from test_mrpack import make_mrpack, entry
import mods
import mrpack
import packs
import modpack_link

DEPS = {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1")
        self.mr.add("lith", "Lithium", "li-1", "lithium-1.jar", b"LI1")
        self.mr.add("jm", "JourneyMap", "jm-1", "journeymap.jar", b"JM")
        for name, content in [("sodium-1.jar", b"SO1"), ("lithium-1.jar", b"LI1"), ("lithium-2.jar", b"LI2"), ("rp.zip", b"RP")]:
            self.mr.files[f"https://cdn.modrinth.com/data/{name}"] = content
        v1 = make_mrpack([entry("mods/sodium-1.jar", b"SO1"), entry("mods/lithium-1.jar", b"LI1"), entry("resourcepacks/rp.zip", b"RP")],
                         DEPS, overrides={"config/x.cfg": "1", "config/y.cfg": "1"})
        self.mr.add("fo", "Fab Opt", "fo-1", "fo-1.mrpack", v1, kind="modpack")
        self.pack = mrpack.install_modpack(self.g, "fo")
        self.d = packs.pack_dir(self.g, self.pack["folder"])

    def test_install_records_link(self):
        link = modpack_link.info(self.d)
        self.assertEqual((link["project_id"], link["version_id"], link["title"]), ("fo", "fo-1", "Fab Opt"))
        self.assertEqual(sorted(link["files"]), ["mods/lithium-1.jar", "mods/sodium-1.jar", "resourcepacks/rp.zip"])
        self.assertTrue(link["can_update"])

    def test_locked_flags(self):
        (self.d / "mods" / "journeymap.jar").write_bytes(b"JM")
        (self.d / "mods" / "lithium-1.jar").rename(self.d / "mods" / "lithium-1.jar.disabled")
        self.assertTrue(modpack_link.is_locked(self.d, "mod", "fabric", "sodium-1.jar"))
        self.assertTrue(modpack_link.is_locked(self.d, "mod", "fabric", "lithium-1.jar.disabled"))
        self.assertTrue(modpack_link.is_locked(self.d, "resourcepack", "fabric", "rp.zip"))
        self.assertFalse(modpack_link.is_locked(self.d, "mod", "fabric", "journeymap.jar"))
        self.assertEqual(modpack_link.locked_project_ids(self.d), {"sodium", "lith"})

    def test_bundled_mods_not_on_modrinth_are_from_the_modpack(self):
        v = make_mrpack([entry("mods/sodium-1.jar", b"SO1")], DEPS,
                        overrides={"mods/custom-mod.jar": "CUSTOM", "mods/old-extra.jar": "OLD", "shaderpacks/pack.zip": "SP",
                                   "config/c.cfg": "1"})
        self.mr.add("bp", "Bundled Pack", "bp-1", "bp-1.mrpack", v, kind="modpack")
        pack = mrpack.install_modpack(self.g, "bp")
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertTrue(modpack_link.is_locked(d, "mod", "fabric", "custom-mod.jar"), "bundled mod not on Modrinth")
        self.assertTrue(modpack_link.is_locked(d, "shader", "fabric", "pack.zip"))
        (d / "mods" / "mine.jar").write_bytes(b"MINE")
        self.assertFalse(modpack_link.is_locked(d, "mod", "fabric", "mine.jar"), "your own mods aren't")
        # turned off; then an update brings a new copy of it and drops another bundled mod
        (d / "mods" / "custom-mod.jar").rename(d / "mods" / "custom-mod.jar.disabled")
        v2 = make_mrpack([entry("mods/sodium-1.jar", b"SO1")], DEPS, overrides={"mods/custom-mod.jar": "CUSTOM2", "config/c.cfg": "2"})
        self.mr.add("bp", "Bundled Pack", "bp-2", "bp-2.mrpack", v2, kind="modpack")
        modpack_link.update(self.g, pack["folder"], "bp-2")
        self.assertEqual((d / "mods" / "custom-mod.jar.disabled").read_bytes(), b"CUSTOM2", "updated, and still off")
        self.assertFalse((d / "mods" / "custom-mod.jar").exists())
        self.assertFalse((d / "mods" / "old-extra.jar").exists(), "a bundled mod the new version dropped is removed")
        self.assertFalse((d / "shaderpacks" / "pack.zip").exists())
        self.assertTrue((d / "mods" / "mine.jar").is_file(), "yours stay")

    def test_stopped_modpack_update_keeps_its_downloads(self):
        import store
        store.configure(self.g / "cache")
        v2 = make_mrpack([entry("mods/sodium-1.jar", b"SO1"), entry("mods/lithium-2.jar", b"LI2"), entry("mods/new.jar", b"NEW")], DEPS)
        self.mr.add("fo", "Fab Opt", "fo-2", "fo-2.mrpack", v2, kind="modpack")
        with self.assertRaises(mods.ModError):  # new.jar isn't on the CDN: it stops part-way
            modpack_link.update(self.g, self.pack["folder"], "fo-2")
        self.assertTrue(store.has(mrpack.hashlib.sha1(b"LI2").hexdigest()), "lithium-2 kept for next time")
        self.mr.files["https://cdn.modrinth.com/data/new.jar"] = b"NEW"
        del self.mr.files["https://cdn.modrinth.com/data/lithium-2.jar"]  # next try must use the kept copy
        modpack_link.update(self.g, self.pack["folder"], "fo-2")
        self.assertEqual((self.d / "mods" / "lithium-2.jar").read_bytes(), b"LI2")

    def test_unlink(self):
        modpack_link.unlink(self.d)
        self.assertIsNone(modpack_link.info(self.d))
        self.assertFalse(modpack_link.is_locked(self.d, "mod", "fabric", "sodium-1.jar"))

    def test_update_keeps_added_mods_and_changed_configs(self):
        (self.d / "mods" / "journeymap.jar").write_bytes(b"JM")
        (self.d / "config" / "y.cfg").write_text("mine")
        v2 = make_mrpack([entry("mods/sodium-1.jar", b"SO1"), entry("mods/lithium-2.jar", b"LI2")],
                         {"minecraft": "1.21.1", "fabric-loader": "0.17.0"}, overrides={"config/x.cfg": "2", "config/y.cfg": "2", "config/z.cfg": "new"})
        self.mr.add("fo", "Fab Opt", "fo-2", "fo-2.mrpack", v2, kind="modpack")
        calls = []
        modpack_link.update(self.g, self.pack["folder"], "fo-2", progress=lambda *a: calls.append(a))
        self.assertEqual(sorted(p.name for p in (self.d / "mods").iterdir()), ["journeymap.jar", "lithium-2.jar", "sodium-1.jar"])
        self.assertFalse((self.d / "resourcepacks" / "rp.zip").exists(), "files dropped by the new version are removed")
        self.assertEqual((self.d / "config" / "x.cfg").read_text(), "2")
        self.assertEqual((self.d / "config" / "y.cfg").read_text(), "mine", "configs you changed are kept")
        self.assertEqual((self.d / "config" / "z.cfg").read_text(), "new")
        p = packs.get_pack(self.g, self.pack["folder"])
        self.assertEqual((p["loader_version"], p["modpack"]["version_id"]), ("0.17.0", "fo-2"))
        self.assertTrue(calls)

    def test_imported_file_is_locked_but_cannot_update(self):
        data = make_mrpack([entry("mods/sodium-1.jar", b"SO1")], DEPS)
        p = mrpack.install_mrpack_bytes(self.g, data)
        d = packs.pack_dir(self.g, p["folder"])
        link = modpack_link.info(d)
        self.assertEqual((link["project_id"], link["can_update"]), (None, False))
        self.assertTrue(modpack_link.is_locked(d, "mod", "fabric", "sodium-1.jar"))


class LinkApiTests(LinkTests):
    def setUp(self):
        super().setUp()
        import server, mods_api, packs_api, details_api, tasks  # noqa: F401
        self.server, self.tasks = server, tasks
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = self.g, self.g / "config.json"
        packs_api.select(self.pack["folder"])
        mods_api.RUN = lambda fn: fn()
        __import__('helpers').reset_queue()
        tasks.finish()

    def call(self, m, path, body=None, q=None):
        return self.server.API[(m, path)](q or {}, body or {})

    def test_routes_enforce_the_lock(self):
        (self.d / "mods" / "journeymap.jar").write_bytes(b"JM")
        items = {m["file"]: m for m in self.call("GET", "/api/installed", q={"kind": "mod"})[1]["items"]}
        self.assertTrue(items["sodium-1.jar"]["locked"])
        self.assertFalse(items["journeymap.jar"]["locked"])
        local = {m["file"]: m for m in self.call("GET", "/api/installed", q={"kind": "mod", "local": "1"})[1]["items"]}
        self.assertTrue(local["sodium-1.jar"]["locked"])
        status, body = self.call("POST", "/api/remove", {"kind": "mod", "file": "sodium-1.jar"})
        self.assertEqual(status, 400)
        self.assertIn("unlink", body["error"].lower())
        self.assertEqual(self.call("POST", "/api/toggle", {"kind": "mod", "file": "sodium-1.jar"})[0], 200)
        self.call("POST", "/api/install-version", {"kind": "mod", "version_id": "so-1"})
        self.assertIn("modpack", self.tasks.snapshot()["error"])
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"SO2")
        self.call("POST", "/api/update-all", {"kind": "mod"})
        self.assertTrue((self.d / "mods" / "sodium-1.jar.disabled").exists())
        self.assertFalse((self.d / "mods" / "sodium-2.jar").exists())
        info = self.call("GET", "/api/modpack-info")[1]
        self.assertEqual((info["linked"], info["title"], info["can_update"]), (True, "Fab Opt", True))
        self.assertEqual(self.call("POST", "/api/remove", {"kind": "mod", "file": "journeymap.jar"})[0], 200)
        self.assertEqual(self.call("POST", "/api/modpack/unlink")[0], 200)
        self.assertEqual(self.call("POST", "/api/remove", {"kind": "mod", "file": "lithium-1.jar"})[0], 200)

    def test_update_route(self):
        v2 = make_mrpack([entry("mods/sodium-1.jar", b"SO1")], DEPS)
        self.mr.add("fo", "Fab Opt", "fo-2", "fo-2.mrpack", v2, kind="modpack")
        versions = self.call("GET", "/api/modpack-versions")[1]["items"]
        self.assertEqual([v["id"] for v in versions], ["fo-2", "fo-1"])
        self.assertEqual(self.call("POST", "/api/modpack/update", {"version_id": "fo-2"}), (200, {"started": True}))
        self.assertIsNone(self.tasks.snapshot()["error"])
        self.assertEqual(self.call("GET", "/api/modpack-info")[1]["version_id"], "fo-2")


if __name__ == "__main__":
    unittest.main()


class SlugVersusIdTests(unittest.TestCase):
    def test_link_records_modrinth_project_id_not_the_slug_used(self):
        g = Path(tempfile.mkdtemp())
        mr = FakeModrinth()
        mods.SUBMIT = mr
        mr.files["https://cdn.modrinth.com/data/sodium-1.jar"] = b"SO1"
        mr.add("fo", "Fab Opt", "fo-1", "fo-1.mrpack", make_mrpack([entry("mods/sodium-1.jar", b"SO1")], DEPS), kind="modpack")
        mr.add("fo", "Fab Opt", "fo-2", "fo-2.mrpack", make_mrpack([entry("mods/sodium-1.jar", b"SO1")], DEPS), kind="modpack")
        for v in mr.versions["fo"]:
            v["project_id"] = "AbC123"   # Modrinth's real id; "fo" plays the slug
        mr.versions["fo"].reverse()      # newest first: install fo-1... then update to fo-2
        mr.versions["fo"].reverse()
        pack = mrpack.install_modpack(g, "fo")
        d = packs.pack_dir(g, pack["folder"])
        self.assertEqual(modpack_link.info(d)["project_id"], "AbC123")
        other = "fo-1" if modpack_link.info(d)["version_id"] == "fo-2" else "fo-2"
        modpack_link.update(g, pack["folder"], other)
        self.assertEqual(modpack_link.info(d)["version_id"], other)
