"""'Add a file…': a file from your PC goes into the folder it belongs in, or is refused."""
import io
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import relay  # noqa: F401
import mods


def make(entries, name="x.zip"):
    d = Path(tempfile.mkdtemp())
    p = d / name
    with zipfile.ZipFile(p, "w") as z:
        for e in entries:
            z.writestr(e, "{}")
    return p


FABRIC_MOD = ["fabric.mod.json", "com/x/A.class"]
FORGE_MOD = ["META-INF/mods.toml", "com/x/A.class"]
NEO_MOD = ["META-INF/neoforge.mods.toml", "com/x/A.class"]
RESOURCE = ["pack.mcmeta", "assets/minecraft/textures/a.png"]
DATA = ["pack.mcmeta", "data/x/worldgen/a.json"]
SHADER = ["shaders/composite.fsh", "shaders/lang/en_US.lang"]


class ClassifyTests(unittest.TestCase):
    def kind(self, entries, name="a.zip", loader="fabric"):
        return mods.classify_file(make(entries, name), name, loader)

    def test_each_kind(self):
        self.assertEqual(self.kind(FABRIC_MOD, "sodium.jar"), "mod")
        self.assertEqual(self.kind(RESOURCE, "faithful.zip"), "resourcepack")
        self.assertEqual(self.kind(DATA, "terralith.zip"), "datapack")
        self.assertEqual(self.kind(SHADER, "bsl.zip"), "shader")
        self.assertEqual(self.kind(RESOURCE + ["data/x/a.json"], "both.zip"), "resourcepack", "has textures: a resource pack")

    def test_mod_must_suit_the_loader(self):
        self.assertEqual(self.kind(FABRIC_MOD, "a.jar", "quilt"), "mod", "Quilt runs Fabric mods")
        self.assertEqual(self.kind(FORGE_MOD, "a.jar", "neoforge"), "mod")
        self.assertEqual(self.kind(NEO_MOD + ["fabric.mod.json"], "a.jar", "fabric"), "mod", "made for both")
        with self.assertRaisesRegex(mods.ModError, "is a Forge mod — this modpack uses Fabric"):
            self.kind(FORGE_MOD, "jei.jar", "fabric")
        with self.assertRaisesRegex(mods.ModError, "is a Fabric mod — this modpack uses NeoForge"):
            self.kind(FABRIC_MOD, "sodium.jar", "neoforge")
        with self.assertRaisesRegex(mods.ModError, "no mod loader"):
            self.kind(FABRIC_MOD, "sodium.jar", "vanilla")

    def test_anything_else_is_refused(self):
        with self.assertRaisesRegex(mods.ModError, "isn't a mod, resource pack, shader or data pack"):
            self.kind(["readme.txt"], "stuff.zip")
        with self.assertRaisesRegex(mods.ModError, "isn't a mod, resource pack, shader or data pack"):
            self.kind(["com/x/A.class", "META-INF/MANIFEST.MF"], "library.jar")
        with self.assertRaisesRegex(mods.ModError, r"\.jar or \.zip"):
            self.kind(RESOURCE, "photo.png")
        with self.assertRaisesRegex(mods.ModError, "isn't a proper"):
            p = Path(tempfile.mkdtemp()) / "broken.zip"
            p.write_bytes(b"not a zip")
            mods.classify_file(p, "broken.zip", "fabric")
        with self.assertRaisesRegex(mods.ModError, "is a modpack — use"):
            self.kind(["modrinth.index.json"], "pack.mrpack")
        with self.assertRaisesRegex(mods.ModError, "CurseForge modpack"):
            self.kind(["manifest.json", "overrides/config/a.toml"], "cf.zip")


class AddFileTests(unittest.TestCase):
    def setUp(self):
        self.pack = Path(tempfile.mkdtemp())

    def test_goes_into_the_right_folder(self):
        cases = [(FABRIC_MOD, "sodium.jar", "mods"), (RESOURCE, "faithful.zip", "resourcepacks"),
                 (SHADER, "bsl.zip", "shaderpacks"), (DATA, "terralith.zip", "new-world-datapacks")]
        for entries, name, folder in cases:
            r = mods.add_file(self.pack, make(entries, name), name, loader="fabric")
            self.assertEqual((r["folder"], r["file"], r["replaced"]), (folder, name, False))
            self.assertTrue((self.pack / folder / name).is_file(), name)

    def test_vanilla_shaders_go_with_resource_packs(self):
        r = mods.add_file(self.pack, make(SHADER, "vshader.zip"), "vshader.zip", loader="vanilla")
        self.assertEqual(r["folder"], "resourcepacks")

    def test_replacing_and_turned_off_copies(self):
        (self.pack / "mods").mkdir()
        (self.pack / "mods" / "sodium.jar.disabled").write_bytes(b"old")
        r = mods.add_file(self.pack, make(FABRIC_MOD, "sodium.jar"), "sodium.jar", loader="fabric")
        self.assertTrue(r["replaced"])
        self.assertEqual(sorted(p.name for p in (self.pack / "mods").iterdir()), ["sodium.jar"])

    def test_odd_names_are_made_safe_or_refused(self):
        r = mods.add_file(self.pack, make(RESOURCE, "x.zip"), "..\\..\\evil.zip", loader="fabric")
        self.assertEqual(r["file"], "evil.zip")
        self.assertTrue((self.pack / "resourcepacks" / "evil.zip").is_file())
        with self.assertRaises(mods.ModError):
            mods.add_file(self.pack, make(RESOURCE, "x.zip"), "../", loader="fabric")
        with self.assertRaisesRegex(mods.ModError, "mods are .jar"):
            mods.add_file(self.pack, make(FABRIC_MOD, "x.zip"), "mod.zip", loader="fabric")

    def test_nothing_is_copied_when_refused(self):
        with self.assertRaises(mods.ModError):
            mods.add_file(self.pack, make(["readme.txt"], "a.zip"), "a.zip", loader="fabric")
        self.assertEqual(list(self.pack.iterdir()), [])


class RouteTests(unittest.TestCase):
    def test_upload(self):
        import packs
        import packs_api
        import mods_api
        import server
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        mods_api.UPLOADS = g / "uploads"
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        route = server.RAW_API[("POST", "/api/add-file")]
        data = make(RESOURCE, "f.zip").read_bytes()
        status, r = route({"name": "faithful.zip"}, io.BytesIO(data), len(data))
        self.assertEqual((status, r["kind"], r["label"], r["folder"]), (200, "resourcepack", "resource pack", "resourcepacks"))
        self.assertTrue((g / "packs" / p["folder"] / "resourcepacks" / "faithful.zip").is_file())
        data = make(FORGE_MOD, "j.jar").read_bytes()
        status, r = route({"name": "jei.jar"}, io.BytesIO(data), len(data))
        self.assertEqual(status, 400)
        self.assertIn("Forge mod", r["error"])
        status, r = route({"name": "cut.zip"}, io.BytesIO(data[:10]), len(data))
        self.assertEqual(status, 400)
        self.assertIn("stopped part-way", r["error"])
        self.assertEqual(list((g / "uploads").iterdir()), [], "uploads are always cleaned up")


if __name__ == "__main__":
    unittest.main()
