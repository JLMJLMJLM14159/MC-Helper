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
