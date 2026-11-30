import json
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401  (sys.path)
import packs


class PackTests(unittest.TestCase):

    def setUp(self):
        self.g = Path(tempfile.mkdtemp())

    def new(self, name="Survival+", mc="1.21.1", loader="fabric", lv="0.16.9"):
        return packs.create_pack(self.g, name, mc, loader, lv)

    def test_create_writes_pack_json(self):
        p = self.new()
        data = json.loads((self.g / "packs" / p["folder"] / "pack.json").read_text())
        self.assertEqual({k: data[k] for k in ("name", "mc_version", "loader", "loader_version")},
                         {"name": "Survival+", "mc_version": "1.21.1", "loader": "fabric", "loader_version": "0.16.9"})
        self.assertIn("created", data)
        self.assertTrue((self.g / "packs" / p["folder"] / "mods").is_dir())

    def test_slugs_are_safe_and_unique(self):
        for name in ["../x", "CON", "Survival+ 🚀", "a/b\\c", ".hidden", "nul.txt"]:
            p = self.new(name=name)
            d = (self.g / "packs" / p["folder"]).resolve()
            self.assertEqual(d.parent, (self.g / "packs").resolve(), name)
            self.assertNotIn(p["folder"].split(".")[0].upper(), {"CON", "NUL", "PRN", "AUX"})
            self.assertFalse(p["folder"].startswith("."))
        a, b = self.new(name="Same"), self.new(name="Same")
        self.assertNotEqual(a["folder"], b["folder"])

    def test_bad_input(self):
        with self.assertRaises(packs.PackError):
            self.new(name="   ")
        with self.assertRaises(packs.PackError):
            self.new(loader="quilt")

    def test_list_sorted(self):
        self.new(name="b pack")
        self.new(name="A pack")
        self.assertEqual([p["name"] for p in packs.list_packs(self.g)], ["A pack", "b pack"])

    def test_rename_keeps_folder(self):
        p = self.new()
        r = packs.rename_pack(self.g, p["folder"], "New name")
        self.assertEqual((r["folder"], r["name"]), (p["folder"], "New name"))

    def test_duplicate_copies_mods_and_config_not_saves(self):
        p = self.new()
        d = self.g / "packs" / p["folder"]
        (d / "mods" / "a.jar").write_bytes(b"A")
        (d / "config").mkdir()
        (d / "config" / "c.toml").write_text("x")
        (d / "saves" / "World").mkdir(parents=True)
        q = packs.duplicate_pack(self.g, p["folder"], "Copy")
        e = self.g / "packs" / q["folder"]
        self.assertEqual((e / "mods" / "a.jar").read_bytes(), b"A")
        self.assertTrue((e / "config" / "c.toml").exists())
        self.assertFalse((e / "saves").exists())
        self.assertEqual((q["name"], q["mc_version"], q["loader"]), ("Copy", "1.21.1", "fabric"))

    def test_delete_moves_to_deleted_packs(self):
        p = self.new()
        (self.g / "packs" / p["folder"] / "saves" / "World").mkdir(parents=True)
        dest = packs.delete_pack(self.g, p["folder"])
        self.assertFalse((self.g / "packs" / p["folder"]).exists())
        self.assertEqual(dest.parent, self.g / "deleted-packs")
        self.assertTrue((dest / "saves" / "World").is_dir())

    def test_pack_dir_rejects_escape(self):
        self.new()
        for bad in ["..", "../packs", "", "missing", "a/b"]:
            with self.assertRaises(ValueError, msg=bad):
                packs.pack_dir(self.g, bad)

    def test_migrate_once_without_overwriting(self):
        (self.g / "mods").mkdir()
        (self.g / "mods" / "sodium.jar").write_bytes(b"S")
        (self.g / "saves" / "W").mkdir(parents=True)
        (self.g / "options.txt").write_text("fov:90")
        folder = packs.migrate_legacy(self.g)
        self.assertEqual(folder, "1.21.1-fabric")
        d = self.g / "packs" / folder
        self.assertEqual((d / "mods" / "sodium.jar").read_bytes(), b"S")
        self.assertTrue((d / "saves" / "W").is_dir())
        self.assertEqual((d / "options.txt").read_text(), "fov:90")
        self.assertFalse((self.g / "mods").exists())
        meta = json.loads((d / "pack.json").read_text())
        self.assertEqual((meta["name"], meta["mc_version"], meta["loader"]), ("1.21.1 Fabric", "1.21.1", "fabric"))
        self.assertIsNone(packs.migrate_legacy(self.g))

    def test_migrate_skips_when_nothing_or_packs_exist(self):
        self.assertIsNone(packs.migrate_legacy(self.g))
        self.new()
        (self.g / "mods").mkdir()
        self.assertIsNone(packs.migrate_legacy(self.g))
        self.assertTrue((self.g / "mods").exists())


if __name__ == "__main__":
    unittest.main()


class FinalReviewPackTests(unittest.TestCase):

    def setUp(self):
        self.g = Path(tempfile.mkdtemp())

    def legacy(self):
        for d in ("mods", "saves/W", "screenshots", "xaero", "versions/1.21.1", "libraries", "assets", "jvm"):
            (self.g / d).mkdir(parents=True)
        (self.g / "mods" / "a.jar").write_bytes(b"A")
        (self.g / "servers.dat").write_bytes(b"S")
        (self.g / "portablemc_auth.json").write_text("{}")

    def test_migration_moves_all_work_dir_items_only(self):
        self.legacy()
        packs.migrate_legacy(self.g)
        d = self.g / "packs" / "1.21.1-fabric"
        for item in ("mods", "saves", "screenshots", "xaero", "servers.dat"):
            self.assertTrue((d / item).exists(), item)
        for item in ("versions", "libraries", "assets", "jvm", "portablemc_auth.json"):
            self.assertTrue((self.g / item).exists(), item)
            self.assertFalse((d / item).exists(), item)

    def test_failed_migration_still_lists_pack_and_resumes(self):
        import os
        from unittest import mock
        self.legacy()
        real = os.rename

        def flaky(src, dst):
            if Path(src).name == "saves":
                raise PermissionError("locked")
            return real(src, dst)

        with mock.patch.object(packs.os, "rename", flaky):
            with self.assertRaises(OSError):
                packs.migrate_legacy(self.g)
        self.assertEqual([p["folder"] for p in packs.list_packs(self.g)], ["1.21.1-fabric"])
        self.assertTrue((self.g / "saves").exists())
        self.assertEqual(packs.migrate_legacy(self.g), "1.21.1-fabric")
        self.assertTrue((self.g / "packs" / "1.21.1-fabric" / "saves" / "W").is_dir())
        self.assertFalse((self.g / "saves").exists())

    def test_delete_when_folder_locked_leaves_pack_intact(self):
        from unittest import mock
        p = packs.create_pack(self.g, "P", "1.21.1", "fabric", "x")
        with mock.patch.object(packs.os, "rename", side_effect=PermissionError("in use")):
            with self.assertRaises(packs.PackError) as cm:
                packs.delete_pack(self.g, p["folder"])
        self.assertIn("in use", str(cm.exception))
        self.assertIsNotNone(packs.get_pack(self.g, p["folder"]))


class VanillaPackTests(unittest.TestCase):
    def test_create_vanilla_pack(self):
        g = Path(tempfile.mkdtemp())
        p = packs.create_pack(g, "Plain", "1.21.1", "vanilla", "1.21.1")
        self.assertEqual(p["loader"], "vanilla")
