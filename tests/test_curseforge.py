import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import relay  # noqa: F401
import curseforge
import mods
import packs


def cf_zip(files, loader="forge-47.2.0", overrides=None, name="CF Pack"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("manifest.json", json.dumps({
            "minecraft": {"version": "1.20.1", "modLoaders": [{"id": loader, "primary": True}]},
            "manifestType": "minecraftModpack", "manifestVersion": 1, "name": name, "version": "2.0",
            "files": files, "overrides": "overrides"}))
        for path, data in (overrides or {}).items():
            z.writestr(f"overrides/{path}", data)
    return buf.getvalue()


def zip_with(*names):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n in names:
            z.writestr(n, "x")
    return buf.getvalue()


class FakeCF:
    def __init__(self, files):
        self.files = files  # (project, file) -> (name, bytes)
        self.calls = []

    def __call__(self, method, url, headers, body, timeout=120, meter=None):
        self.calls.append(url)
        if not url.startswith("https://www.curseforge.com/api/v1/mods/"):
            return 404, {}, b""
        parts = url.split("/")
        key = (int(parts[-4]), int(parts[-2]))
        if key not in self.files:
            return 404, {}, b""
        name, data = self.files[key]
        return 200, {"content-type": "application/java-archive",
                     "x-final-url": f"https://mediafilez.forgecdn.net/files/1/2/{name.replace(' ', '%20')}"}, data


class CurseForgeTests(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())

    def tearDown(self):
        mods.SUBMIT = None

    def test_import_sorts_files_and_extracts_overrides(self):
        mods.SUBMIT = FakeCF({(1, 10): ("jei 1.jar", b"JEI"), (2, 20): ("complementary.zip", zip_with("shaders/a.fsh")),
                              (3, 30): ("faithful.zip", zip_with("pack.mcmeta", "assets/x.png"))})
        data = cf_zip([{"projectID": 1, "fileID": 10, "required": True}, {"projectID": 2, "fileID": 20},
                       {"projectID": 3, "fileID": 30}, {"projectID": 4, "fileID": 40, "required": False}],
                      overrides={"config/jei.toml": "a=1", "options.txt": "fov:90"})
        pack = curseforge.install_any(self.g, data)
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((pack["name"], pack["mc_version"], pack["loader"], pack["loader_version"]),
                         ("CF Pack", "1.20.1", "forge", "47.2.0"))
        self.assertEqual((d / "mods" / "jei 1.jar").read_bytes(), b"JEI")
        self.assertTrue((d / "shaderpacks" / "complementary.zip").is_file())
        self.assertTrue((d / "resourcepacks" / "faithful.zip").is_file())
        self.assertEqual((d / "config" / "jei.toml").read_text(), "a=1")
        import modpack_link
        link = modpack_link.info(d)
        self.assertEqual((link["title"], link["can_update"]), ("CF Pack", False), "shown as from the modpack; no Update")
        self.assertTrue(modpack_link.is_locked(d, "mod", "forge", "jei 1.jar"))
        self.assertTrue(modpack_link.is_locked(d, "resourcepack", "forge", "faithful.zip"))
        self.assertEqual(len([u for u in mods.SUBMIT.calls if "cfwidget" not in u]), 3, "optional files are skipped")
        self.assertIn("https://www.curseforge.com/api/v1/mods/1/files/10/download", mods.SUBMIT.calls, "no CFWidget answer: the website")

    def test_stopped_import_keeps_what_it_downloaded(self):
        import store
        store.configure(self.g / "cache")
        class Stops(FakeCF):  # Stop is pressed while file 2 downloads
            def __call__(s, method, url, headers, body, timeout=120, meter=None):
                if "/mods/2/" in url:
                    raise mods.relay.RelayError("Stopped")
                return FakeCF.__call__(s, method, url, headers, body)
        mods.SUBMIT = Stops({(1, 10): ("jei.jar", b"JEI")})
        data = cf_zip([{"projectID": 1, "fileID": 10}, {"projectID": 2, "fileID": 20}])
        with self.assertRaises(mods.ModError):
            curseforge.install_any(self.g, data)
        import helpers
        fake = FakeCF({(2, 20): ("b.jar", b"B")})  # next try: jei.jar comes from the cache

        def widget_and_files(method, url, headers, body, timeout=120, meter=None):
            if "cfwidget" in url:  # sizes for the bar
                fake.calls.append(url)
                pid = int(url.rsplit("/", 1)[1])
                return 200, {}, json.dumps({"files": [{"id": pid * 10, "filesize": len(b"JEI" if pid == 1 else b"B")}]}).encode()
            return fake(method, url, headers, body)
        widget_and_files.calls = fake.calls
        mods.SUBMIT = helpers.metered(widget_and_files)
        mods.SUBMIT.calls = fake.calls
        mods.relay.CONTENT_METER.begin(0)
        pack = curseforge.install_any(self.g, data)
        bar = mods.relay.CONTENT_METER.snapshot()
        self.assertEqual((bar["done"], bar["total"]), (4, 4), "the kept jei.jar counts as done, so the bar ends full")
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((d / "mods" / "jei.jar").read_bytes(), b"JEI")
        self.assertEqual(len([u for u in mods.SUBMIT.calls if "cfwidget" not in u]), 1, "only the missing file was downloaded")

    def test_refused_file_tries_the_other_server_then_carries_on(self):
        class CF(FakeCF):
            def __call__(s, method, url, headers, body, timeout=120, meter=None):
                s.calls.append(url)
                if url.endswith("/mods/1/files/10/download"):  # the website sends us to edge, which refuses
                    return 403, {"x-final-url": "https://edge.forgecdn.net/files/10/1/one.jar?api-key=x"}, b"no"
                if url == "https://mediafilez.forgecdn.net/files/10/1/one.jar":
                    return 200, {}, b"ONE"
                if url.endswith("/mods/2/files/20/download"):  # bot check, nowhere else to try
                    return 403, {"x-final-url": url}, b"<html><title>Just a moment...</title>"
                return FakeCF.__call__(s, method, url, headers, body)
        mods.SUBMIT = CF({(3, 30): ("three.jar", b"THREE")})
        pack = curseforge.install_any(self.g, cf_zip([{"projectID": 1, "fileID": 10}, {"projectID": 3, "fileID": 30},
                                                      {"projectID": 2, "fileID": 20}]))
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((d / "mods" / "one.jar").read_bytes(), b"ONE", "got it from the other file server")
        self.assertTrue((d / "mods" / "three.jar").is_file(), "the rest of the pack is still made")
        self.assertEqual([(m["project"], m["file"]) for m in pack["missing"]], [(2, 20)])
        self.assertIn("bot check", pack["missing"][0]["why"])
        msg = curseforge.missing_message(pack)
        self.assertIn("https://www.curseforge.com/projects/2 (file 20)", msg)
        self.assertIn("www.curseforge.com said HTTP 403", msg)

    def test_names_and_sizes_from_cfwidget_then_file_servers(self):
        calls = []

        def submit(method, url, headers, body, timeout=120, meter=None):
            calls.append(url)
            if url.startswith("https://www.curseforge.com/"):
                return 403, {"x-final-url": url}, b"<title>Just a moment...</title>"
            if url == "https://api.cfwidget.com/1367308":
                return 200, {}, json.dumps({"files": [{"id": 7129617, "name": "MalfuCombatDatapack-1.21.1+_V3.1.zip", "filesize": 244082}]}).encode()
            if url == "https://api.cfwidget.com/238222":
                return 200, {}, json.dumps({"files": [{"id": 4712063, "name": "jei-1.20.1.jar", "filesize": 3}]}).encode()
            if url == "https://mediafilez.forgecdn.net/files/7129/617/MalfuCombatDatapack-1.21.1%2B_V3.1.zip":
                return 200, {}, zip_with("data/x.json", "pack.mcmeta")
            if url == "https://mediafilez.forgecdn.net/files/4712/63/jei-1.20.1.jar":
                return 200, {}, b"JEI"
            return 404, {}, b""
        mods.SUBMIT = submit
        mods.relay.CONTENT_METER.begin(0)
        pack = curseforge.install_any(self.g, cf_zip([{"projectID": 1367308, "fileID": 7129617},
                                                      {"projectID": 238222, "fileID": 4712063}]))
        self.assertEqual(mods.relay.CONTENT_METER.snapshot()["total"], 244082 + 3, "the bar knows the total size")
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((d / "mods" / "jei-1.20.1.jar").read_bytes(), b"JEI")
        self.assertTrue((d / mods.NEW_WORLD_FOLDER / "MalfuCombatDatapack-1.21.1+_V3.1.zip").is_file())
        self.assertNotIn("missing", pack)
        self.assertEqual(sum(u.startswith("https://www.curseforge.com/") for u in calls), 0,
                         "names known from CFWidget: straight to the file servers, never the website")
        self.assertEqual(sum("cfwidget" in u for u in calls), 2, "one look-up per mod")

    def test_failure_leaves_nothing_and_bad_files_refused(self):
        mods.SUBMIT = FakeCF({})
        with self.assertRaises(mods.ModError):
            curseforge.install_any(self.g, cf_zip([{"projectID": 1, "fileID": 10}]))
        self.assertEqual(packs.list_packs(self.g), [])
        self.assertEqual([p for p in (self.g / "packs").iterdir()], [])
        with self.assertRaisesRegex(mods.ModError, "unsafe"):
            curseforge.install_any(self.g, cf_zip([], overrides={"../evil.txt": "x"}))
        with self.assertRaisesRegex(mods.ModError, "Quilt|quilt"):
            curseforge.install_any(self.g, cf_zip([], loader="quilt-0.20"))
        with self.assertRaises(mods.ModError):
            curseforge.install_any(self.g, b"not a zip")


if __name__ == "__main__":
    unittest.main()
