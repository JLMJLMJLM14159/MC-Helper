import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import relay  # noqa: F401
from test_mods import FakeModrinth
import mods
import mrpack
import packs


def sha1(b):
    return hashlib.sha1(b).hexdigest()


def make_mrpack(files, deps, overrides=None, client_overrides=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("modrinth.index.json", json.dumps({
            "formatVersion": 1, "game": "minecraft", "versionId": "1.0", "name": "Test Pack",
            "files": files, "dependencies": deps}))
        for path, data in (overrides or {}).items():
            z.writestr(f"overrides/{path}", data)
        for path, data in (client_overrides or {}).items():
            z.writestr(f"client-overrides/{path}", data)
    return buf.getvalue()


def entry(path, content, url=None, client="required"):
    return {"path": path, "hashes": {"sha1": sha1(content)}, "env": {"client": client, "server": "required"},
            "downloads": [url or f"https://cdn.modrinth.com/data/{path.split('/')[-1]}"], "fileSize": len(content)}


class MrpackTests(unittest.TestCase):

    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.calls = []

    def publish(self, data, loaders=("fabric",)):
        self.mr.add("pk", "Cool Pack", "pk1", "cool.mrpack", data, loaders=loaders, kind="modpack", game_versions=("1.21.1",))

    def serve(self, path, content, host="cdn.modrinth.com"):
        self.mr.files[f"https://{host}/data/{path.split('/')[-1]}"] = content

    def test_happy_path(self):
        self.serve("mods/sodium.jar", b"SO")
        self.serve("resourcepacks/rp.zip", b"RP")
        self.serve("mods/server-only.jar", b"SV")
        files = [entry("mods/sodium.jar", b"SO"), entry("resourcepacks/rp.zip", b"RP"),
                 entry("mods/server-only.jar", b"SV", client="unsupported")]
        self.publish(make_mrpack(files, {"minecraft": "1.21.1", "fabric-loader": "0.16.9"},
                                 overrides={"config/sodium.json": "{}"}, client_overrides={"options.txt": "fov:90"}))
        mrpack.mods.relay.CONTENT_METER.begin(0)
        pack = mrpack.install_modpack(self.g, "pk", progress=lambda *a: self.calls.append(a))
        self.assertEqual(self.calls[0], ("Downloading the modpack file…", 0, 1))
        # the modpack file itself counts on the bar, as well as the mods
        self.assertGreater(mrpack.mods.relay.CONTENT_METER.snapshot()["done"], len(b"SO") + len(b"RP"))
        self.assertEqual((pack["name"], pack["mc_version"], pack["loader"], pack["loader_version"]),
                         ("Cool Pack", "1.21.1", "fabric", "0.16.9"))
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((d / "mods" / "sodium.jar").read_bytes(), b"SO")
        self.assertEqual((d / "resourcepacks" / "rp.zip").read_bytes(), b"RP")
        self.assertFalse((d / "mods" / "server-only.jar").exists())
        self.assertEqual((d / "config" / "sodium.json").read_text(), "{}")
        self.assertEqual((d / "options.txt").read_text(), "fov:90")
        self.assertEqual(self.calls[-1][1:], (2, 2))

    def test_neoforge_and_forge_dependencies(self):
        for dep, loader in [({"neoforge": "21.1.268"}, "neoforge"), ({"forge": "47.3.0"}, "forge")]:
            self.publish(make_mrpack([], dict({"minecraft": "1.21.1"}, **dep)), loaders=(loader,))
            pack = mrpack.install_modpack(self.g, "pk")
            self.assertEqual((pack["loader"], pack["loader_version"]), (loader, list(dep.values())[0]))
            del self.mr.versions["pk"]

    def test_quilt_rejected_without_making_a_pack(self):
        self.publish(make_mrpack([], {"minecraft": "1.21.1", "quilt-loader": "0.26"}), loaders=("quilt",))
        with self.assertRaises(mods.ModError) as cm:
            mrpack.install_modpack(self.g, "pk")
        self.assertIn("doesn't support", str(cm.exception))
        self.assertEqual(packs.list_packs(self.g), [])

    def test_bad_hash_removes_half_made_pack(self):
        self.serve("mods/a.jar", b"tampered")
        self.publish(make_mrpack([entry("mods/a.jar", b"A")], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        with self.assertRaises(mods.ModError):
            mrpack.install_modpack(self.g, "pk")
        self.assertEqual(packs.list_packs(self.g), [])
        self.assertEqual(list((self.g / "packs").iterdir()), [])

    def test_path_escape_rejected(self):
        for bad in ["../evil.jar", "/abs.jar", "mods/../../evil.jar", "C:/x.jar", "mods\\..\\..\\x.jar"]:
            self.publish(make_mrpack([entry(bad, b"E")], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
            with self.assertRaises(mods.ModError, msg=bad):
                mrpack.install_modpack(self.g, "pk")
            del self.mr.versions["pk"]
        self.assertFalse((self.g / "evil.jar").exists())
        self.assertEqual(packs.list_packs(self.g), [])

    def test_override_escape_rejected(self):
        self.publish(make_mrpack([], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}, overrides={"../../escape.txt": "x"}))
        with self.assertRaises(mods.ModError):
            mrpack.install_modpack(self.g, "pk")
        self.assertFalse((self.g / "escape.txt").exists())

    def test_disallowed_download_host(self):
        e = entry("mods/a.jar", b"A", url="https://evil.example.com/a.jar")
        self.publish(make_mrpack([e], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        with self.assertRaises(mods.ModError):
            mrpack.install_modpack(self.g, "pk")

    def test_github_download_allowed(self):
        self.serve("mods/g.jar", b"G", host="github.com")
        e = entry("mods/g.jar", b"G", url="https://github.com/data/g.jar")
        self.publish(make_mrpack([e], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        pack = mrpack.install_modpack(self.g, "pk")
        self.assertTrue((packs.pack_dir(self.g, pack["folder"]) / "mods" / "g.jar").exists())


if __name__ == "__main__":
    unittest.main()


class ModpackApiTests(unittest.TestCase):
    def test_install_route_creates_and_selects(self):
        import server, mods_api, packs_api, tasks
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        mods_api.RUN = lambda fn: fn()
        __import__('helpers').reset_queue()
        tasks.finish()
        mr = FakeModrinth()
        mods.SUBMIT = mr
        mr.add("pk", "Cool Pack", "pk1", "cool.mrpack", make_mrpack([], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}),
               loaders=("fabric",), kind="modpack")
        status, body = server.API[("POST", "/api/install-modpack")]({}, {"project_id": "pk"})
        self.assertEqual((status, body), (200, {"started": True}))
        self.assertIsNone(tasks.snapshot()["error"])
        listed = server.API[("GET", "/api/packs")]({}, {})[1]
        self.assertEqual([p["name"] for p in listed["packs"]], ["Cool Pack"])
        self.assertEqual(listed["selected"], listed["packs"][0]["folder"])
        status, res = server.API[("GET", "/api/browse")]({"kind": "modpack", "q": "cool"}, {})
        self.assertEqual([h["title"] for h in res["hits"]], ["Cool Pack"])


class FinalReviewMrpackTests(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr

    def publish(self, data):
        self.mr.add("pk", "Cool Pack", "pk1", "cool.mrpack", data, loaders=("fabric",), kind="modpack")

    def test_cannot_overwrite_pack_json(self):
        deps = {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}
        for files, ov in [([entry("pack.json", b"{}")], None), ([entry("PACK.JSON", b"{}")], None),
                          ([], {"pack.json": "{}"}), ([], {"Pack.Json.part": "{}"})]:
            for f in files:
                self.mr.files[f["downloads"][0]] = b"{}"
            self.publish(make_mrpack(files, deps, overrides=ov))
            with self.assertRaises(mods.ModError):
                mrpack.install_modpack(self.g, "pk")
            del self.mr.versions["pk"]
        self.assertEqual(packs.list_packs(self.g), [])

    def test_install_a_chosen_modpack_version(self):
        self.mr.files["https://cdn.modrinth.com/data/old.jar"] = b"OLD"
        self.mr.files["https://cdn.modrinth.com/data/new.jar"] = b"NEW"
        self.mr.add("pk", "Cool Pack", "pk-old", "cool-1.mrpack",
                    make_mrpack([entry("mods/old.jar", b"OLD")], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}),
                    loaders=("fabric",), kind="modpack")
        self.publish(make_mrpack([entry("mods/new.jar", b"NEW")], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        pack = mrpack.install_modpack(self.g, "pk", version_id="pk-old")
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertTrue((d / "mods" / "old.jar").is_file())
        self.assertFalse((d / "mods" / "new.jar").exists())
        self.assertEqual(packs._read(d)["modpack"]["version_id"], "pk-old")

    def test_interrupted_install_keeps_downloaded_files(self):
        import store
        store.configure(self.g / "cache")
        self.mr.files["https://cdn.modrinth.com/data/a.jar"] = b"A"
        self.publish(make_mrpack([entry("mods/a.jar", b"A"), entry("mods/b.jar", b"B")],
                                 {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        with self.assertRaises(mods.ModError):  # b.jar isn't on the CDN
            mrpack.install_modpack(self.g, "pk")
        self.assertTrue(store.has(hashlib.sha1(b"A").hexdigest()), "a.jar kept for next time")
        self.mr.files["https://cdn.modrinth.com/data/b.jar"] = b"B"
        del self.mr.files["https://cdn.modrinth.com/data/a.jar"]  # only b.jar needs downloading now
        mods.relay.CONTENT_METER.begin(0)  # (the fake Modrinth counts downloads on the meter)
        pack = mrpack.install_modpack(self.g, "pk")
        bar = mods.relay.CONTENT_METER.snapshot()
        self.assertEqual(bar["done"], bar["total"], "the saved a.jar counts as done, so the bar ends full")
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((d / "mods" / "a.jar").read_bytes(), b"A")

    def test_pack_hidden_until_install_finishes(self):
        self.mr.files["https://cdn.modrinth.com/data/a.jar"] = b"A"
        self.publish(make_mrpack([entry("mods/a.jar", b"A")], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        seen = []
        mrpack.install_modpack(self.g, "pk", progress=lambda *a: seen.append(packs.list_packs(self.g)))
        self.assertEqual(seen, [[], []])  # modpack file, then a.jar: never visible yet
        self.assertEqual([p["name"] for p in packs.list_packs(self.g)], ["Cool Pack"])
        self.assertEqual([p.name for p in (self.g / "packs").iterdir() if p.name.startswith(".")], [])

    def test_size_limits(self):
        old = (mrpack.MAX_FILE_BYTES, mrpack.MAX_TOTAL_BYTES)
        try:
            mrpack.MAX_FILE_BYTES = 10
            self.publish(make_mrpack([], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}, overrides={"config/big.txt": "x" * 50}))
            with self.assertRaises(mods.ModError) as cm:
                mrpack.install_modpack(self.g, "pk")
            self.assertIn("too large", str(cm.exception))
            del self.mr.versions["pk"]
            e = entry("mods/a.jar", b"A")
            e["fileSize"] = 999
            self.publish(make_mrpack([e], {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
            with self.assertRaises(mods.ModError):
                mrpack.install_modpack(self.g, "pk")
        finally:
            mrpack.MAX_FILE_BYTES, mrpack.MAX_TOTAL_BYTES = old
        self.assertEqual(packs.list_packs(self.g), [])


class ExportImportTests(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1")
        p = packs.create_pack(self.g, "My Pack", "1.21.1", "fabric", "0.16.9")
        self.folder = p["folder"]
        d = self.g / "packs" / self.folder
        (d / "mods" / "sodium-1.jar").write_bytes(b"SO1")
        (d / "mods" / "handmade.jar").write_bytes(b"HM")
        (d / "mods" / "off.jar.disabled").write_bytes(b"OFF")
        (d / "config").mkdir()
        (d / "config" / "sodium.json").write_text('{"x": 1}')
        (d / "saves" / "W").mkdir(parents=True)
        (d / "options.txt").write_text("fov:90")

    def test_export_leaves_out_notes(self):
        packs.update_pack_info(self.g, self.folder, notes="my secret notes")
        index = json.loads(zipfile.ZipFile(io.BytesIO(mrpack.export_pack(self.g, self.folder))).read("modrinth.index.json"))
        self.assertNotIn("my secret", json.dumps(index))

    def test_export_index_and_overrides(self):
        data = mrpack.export_pack(self.g, self.folder)
        z = zipfile.ZipFile(io.BytesIO(data))
        index = json.loads(z.read("modrinth.index.json"))
        self.assertEqual((index["name"], index["game"], index["dependencies"]),
                         ("My Pack", "minecraft", {"minecraft": "1.21.1", "fabric-loader": "0.16.9"}))
        self.assertEqual([(f["path"], f["downloads"][0]) for f in index["files"]],
                         [("mods/sodium-1.jar", "https://cdn.modrinth.com/sodium-1.jar")])
        f = index["files"][0]
        self.assertEqual((f["hashes"]["sha1"], f["hashes"]["sha512"], f["fileSize"]),
                         (sha1(b"SO1"), hashlib.sha512(b"SO1").hexdigest(), 3))
        names = set(z.namelist())
        self.assertIn("overrides/mods/handmade.jar", names)
        self.assertIn("overrides/config/sodium.json", names)
        for left_out in ("overrides/mods/off.jar.disabled", "overrides/options.txt", "overrides/saves/W", "overrides/pack.json"):
            self.assertFalse(any(n.startswith(left_out) for n in names), left_out)

    def test_export_tree_shows_the_folder_with_the_usual_ticks(self):
        d = self.g / "packs" / self.folder
        (d / "saves" / "W" / "level.dat").write_bytes(b"L" * 10)
        t = mrpack.export_tree(self.g, self.folder)
        tops = {e["path"]: e for e in t["entries"]}
        self.assertEqual(set(tops), {"mods", "config", "saves", "options.txt"}, "pack.json and empty folders aren't offered")
        self.assertEqual([c["path"] for c in tops["mods"]["children"]], ["mods/handmade.jar", "mods/sodium-1.jar"],
                         "turned-off mods aren't offered")
        self.assertEqual((tops["saves"]["files"], tops["saves"]["size"]), (1, 10))
        self.assertEqual([c["path"] for c in tops["saves"]["children"]], ["saves/W"])
        self.assertEqual(sorted(t["chosen"]), ["config", "mods", "resourcepacks", "shaderpacks"])
        self.assertEqual((t["name"], t["version"], t["summary"]), ("My Pack", "1.0.0", ""))

    def test_export_only_what_you_pick(self):
        d = self.g / "packs" / self.folder
        (d / "saves" / "W" / "level.dat").write_bytes(b"L")
        (d / "saves" / "Other").mkdir()
        (d / "saves" / "Other" / "level.dat").write_bytes(b"O")
        data = mrpack.export_pack(self.g, self.folder, paths=["mods/sodium-1.jar", "options.txt", "saves/W"],
                                  name="Cool Pack", version="2.1", summary="Just the good stuff")
        z = zipfile.ZipFile(io.BytesIO(data))
        index = json.loads(z.read("modrinth.index.json"))
        self.assertEqual((index["name"], index["versionId"], index["summary"]), ("Cool Pack", "2.1", "Just the good stuff"))
        self.assertEqual([f["path"] for f in index["files"]], ["mods/sodium-1.jar"], "known to Modrinth: downloaded on import")
        self.assertEqual(sorted(n for n in z.namelist() if n.startswith("overrides/")),
                         ["overrides/options.txt", "overrides/saves/W/level.dat"], "nothing you didn't pick")
        for bad in (["../other-pack/mods"], ["/etc/passwd"], ["mods/../../x"]):
            with self.assertRaises(ValueError):
                mrpack.export_pack(self.g, self.folder, paths=bad)
        z2 = zipfile.ZipFile(io.BytesIO(mrpack.export_pack(self.g, self.folder, paths=["pack.json", "mods/off.jar.disabled"])))
        self.assertEqual([n for n in z2.namelist() if n.startswith("overrides/")], [], "never MC Helper's own file or turned-off mods")

    def test_export_route_remembers_the_choice(self):
        import server, mods_api, packs_api
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = self.g, self.g / "config.json"
        packs_api.select(self.folder)
        mods_api.OPEN_FOLDER = lambda p: None
        status, body = server.API[("POST", "/api/export-modpack")]({}, {"paths": ["config"], "name": "N", "version": "3", "summary": ""})
        self.assertEqual(status, 200)
        z = zipfile.ZipFile(Path(body["path"]))
        self.assertEqual([n for n in z.namelist() if n.startswith("overrides/")], ["overrides/config/sodium.json"])
        status, tree = server.API[("GET", "/api/export-tree")]({}, {})
        self.assertEqual((tree["chosen"], tree["name"], tree["version"]), (["config"], "N", "3"))
        self.assertEqual(server.API[("POST", "/api/export-modpack")]({}, {"paths": []})[0], 400)

    def test_round_trip_import(self):
        data = mrpack.export_pack(self.g, self.folder)
        pack = mrpack.install_mrpack_bytes(self.g, data)
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual((pack["name"], pack["loader"], pack["loader_version"]), ("My Pack", "fabric", "0.16.9"))
        self.assertEqual(sorted(p.name for p in (d / "mods").iterdir()), ["handmade.jar", "sodium-1.jar"])
        self.assertEqual((d / "config" / "sodium.json").read_text(), '{"x": 1}')

    def test_import_from_a_file_on_disk(self):
        f = self.g.parent / "upload.mrpack"
        f.write_bytes(mrpack.export_pack(self.g, self.folder))
        pack = mrpack.install_mrpack_bytes(self.g, f)
        d = packs.pack_dir(self.g, pack["folder"])
        self.assertEqual(sorted(p.name for p in (d / "mods").iterdir()), ["handmade.jar", "sodium-1.jar"])
        f.unlink()  # the zip was closed (matters on Windows)
        bad = self.g.parent / "bad.mrpack"
        bad.write_bytes(b"not a zip")
        with self.assertRaises(mrpack.mods.ModError):
            mrpack.install_mrpack_bytes(self.g, bad)

    def test_streamed_upload_route(self):
        import http.client, threading, server, mods_api, packs_api, tasks
        from helpers import relay as relay_mod
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = self.g, self.g / "config.json"
        mods_api.RUN = lambda fn: fn()
        __import__('helpers').reset_queue()
        mods_api.UPLOADS = self.g.parent / "uploads"
        tasks.finish()
        srv = server.make_server(port=0, relay_obj=relay_mod.Relay())
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]

        def post(body):
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            conn.request("POST", "/api/import-modpack-file", body=body,
                         headers={"Host": f"127.0.0.1:{port}", "X-MC-Helper": "1", "Content-Type": "application/octet-stream"})
            res = conn.getresponse()
            return res.status, res.read()
        try:
            data = mrpack.export_pack(self.g, self.folder)
            self.assertEqual(post(data)[0], 200)
            self.assertEqual(tasks.snapshot()["error"], None)
            self.assertEqual(len(packs.list_packs(self.g)), 2)
            self.assertEqual(list(mods_api.UPLOADS.iterdir()), [])  # temp file cleaned up
            self.assertEqual(post(b"junk")[0], 200)
            self.assertIn("valid", tasks.snapshot()["error"])
            self.assertEqual(list(mods_api.UPLOADS.iterdir()), [])
            self.assertEqual(post(b"")[0], 411)
            tasks.start("busy", 1)
            self.assertEqual(post(data)[0], 200)  # waits in the queue
            self.assertEqual(len(list(mods_api.UPLOADS.iterdir())), 1)
            server.API[("POST", "/api/queue/clear")]({}, {})
            tasks.finish()
            self.assertEqual(list(mods_api.UPLOADS.iterdir()), [], "removing it from the queue deletes the upload")
        finally:
            srv.shutdown()

    def test_import_route_and_export_route(self):
        import base64, server, mods_api, packs_api, tasks
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = self.g, self.g / "config.json"
        packs_api.select(self.folder)
        mods_api.RUN = lambda fn: fn()
        __import__('helpers').reset_queue()
        opened = []
        mods_api.OPEN_FOLDER = lambda p: opened.append(p)
        tasks.finish()
        status, body = server.API[("POST", "/api/export-modpack")]({}, {})
        self.assertEqual(status, 200)
        out = self.g.parent / body["file"] if False else Path(body["path"])
        self.assertTrue(out.is_file() and out.suffix == ".mrpack")
        self.assertEqual(opened, [out.parent])
        status, body = server.API[("POST", "/api/import-modpack")]({}, {"mrpack_b64": base64.b64encode(out.read_bytes()).decode()})
        self.assertEqual((status, tasks.snapshot()["error"]), (200, None))
        self.assertEqual(len(packs.list_packs(self.g)), 2)
        self.assertEqual(server.API[("POST", "/api/import-modpack")]({}, {"mrpack_b64": "bm90IGEgemlw"})[0], 200)
        self.assertIn("valid", tasks.snapshot()["error"])
