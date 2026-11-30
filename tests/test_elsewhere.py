import hashlib
import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from helpers import FakeWorker, relay
import store
import elsewhere
from portablemc.download import DownloadEntry, DownloadList


def sha1(b):
    return hashlib.sha1(b).hexdigest()


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        store.configure(self.root / "cache")
        self.inbox = self.root / "inbox"
        (self.inbox / "files").mkdir(parents=True)

    def test_add_from_folder_and_zip_then_take(self):
        (self.inbox / "files" / sha1(b"A")).write_bytes(b"A")
        (self.inbox / "files" / "whatever-name.jar").write_bytes(b"B")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("files/x", b"C")
        (self.inbox / "files.zip").write_bytes(buf.getvalue())
        r = store.import_inbox(self.inbox)
        self.assertEqual(r["added"], 3)
        self.assertEqual(list(self.inbox.rglob("*.*")), [], "inbox emptied")
        self.assertTrue(store.has(sha1(b"C")))
        dst = self.root / "out" / "c.bin"
        self.assertTrue(store.take(sha1(b"C"), dst))
        self.assertEqual(dst.read_bytes(), b"C")
        self.assertFalse(store.has(sha1(b"C")))
        self.assertFalse(store.take(sha1(b"missing"), dst))

    def test_download_uses_cache_without_firefox(self):
        (self.inbox / "files" / "a").write_bytes(b"from elsewhere")
        store.import_inbox(self.inbox)
        dst = self.root / "game" / "a.jar"
        dl = DownloadList()
        dl.add(DownloadEntry("https://x.test/a.jar", dst, size=14, sha1=sha1(b"from elsewhere")))
        with FakeWorker({}) as w:  # would 404 if asked
            results = list(dl.download(4))
        self.assertEqual(dst.read_bytes(), b"from elsewhere")
        self.assertEqual(w.seen, [])
        self.assertTrue(results[-1][1].done)


class PlanTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        store.configure(self.root / "cache")

    def test_collect_mode_lists_without_downloading(self):
        dl = DownloadList()
        dl.add(DownloadEntry("https://x.test/a.jar", self.root / "a.jar", size=3, sha1=sha1(b"AAA")))
        dl.add(DownloadEntry("https://x.test/lib.jar", self.root / "lib.jar", size=None, sha1=None))
        with relay.collecting() as got:
            with self.assertRaises(relay.Collected):
                list(dl.download(4))
        self.assertEqual(sorted(e["url"] for e in got), ["https://x.test/a.jar", "https://x.test/lib.jar"])

    def test_curl_list_and_status(self):
        entries = [{"url": "https://x.test/a.jar", "sha1": sha1(b"AAA"), "size": 3, "name": "a.jar"},
                   {"url": "https://x.test/b c.jar", "sha1": None, "size": 5, "name": "b c.jar"}]
        plan = elsewhere.save_plan(self.root / "plans", "Play Survival+", entries)
        text = (self.root / "plans" / "mc-download.txt").read_text()
        self.assertIn('url = "https://x.test/a.jar"', text)
        self.assertIn(f'output = "files/{sha1(b"AAA")}"', text)
        self.assertIn('url = "https://x.test/b%20c.jar"', text)
        self.assertIn('output = "files/b c.jar"', text)
        self.assertEqual((plan["count"], plan["size"]), (2, 8))
        self.assertIn("curl", plan["command"])
        status = elsewhere.status(self.root / "plans")
        self.assertEqual((status["ready"], status["count"]), (0, 2))
        inbox = self.root / "inbox" / "files"
        inbox.mkdir(parents=True)
        (inbox / sha1(b"AAA")).write_bytes(b"AAA")
        (inbox / "b c.jar").write_bytes(b"BBBBB")
        store.import_inbox(self.root / "inbox")
        status = elsewhere.status(self.root / "plans")
        self.assertEqual((status["ready"], status["missing"]), (2, []))


if __name__ == "__main__":
    unittest.main()


class ElsewhereApiTests(unittest.TestCase):
    def setUp(self):
        import server, mods_api, packs_api, tasks, elsewhere_api, packs, mods, game  # noqa: F401
        from test_mods import FakeModrinth
        from test_mrpack import make_mrpack, entry
        self.server, self.tasks, self.packs, self.mods, self.game = server, tasks, packs, mods, game
        self.g = Path(tempfile.mkdtemp())
        store.configure(self.g / "cache")
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = self.g / "game", self.g / "config.json"
        elsewhere_api.PLAN_DIR, elsewhere_api.INBOX = self.g / "download-elsewhere", self.g / "inbox"
        mods_api.RUN = lambda fn: fn()
        tasks.finish()
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        pack_file = make_mrpack([entry("mods/big.jar", b"BIG MOD"), entry("mods/small.jar", b"SMALL")],
                                {"minecraft": "1.21.1", "fabric-loader": "0.16.9"})
        self.mr.add("pk", "Big Pack", "pk1", "big.mrpack", pack_file, kind="modpack")

    def call(self, m, path, body=None, q=None):
        return self.server.API[(m, path)](q or {}, body or {})

    def test_modpack_round_trip_through_inbox(self):
        self.assertEqual(self.call("POST", "/api/elsewhere/modpack", {"project_id": "pk"})[0], 200)
        self.assertIsNone(self.tasks.snapshot()["error"])
        st = self.call("GET", "/api/elsewhere")[1]
        self.assertEqual((st["title"], st["count"], st["ready"]), ("Modpack Big Pack", 2, 0))
        self.assertIn('url = "https://cdn.modrinth.com/data/big.jar"', self.call("GET", "/api/elsewhere/list")[1]["text"])
        inbox = self.g / "inbox" / "files"
        inbox.mkdir(parents=True)
        (inbox / sha1(b"BIG MOD")).write_bytes(b"BIG MOD")
        (inbox / sha1(b"SMALL")).write_bytes(b"SMALL")
        r = self.call("POST", "/api/elsewhere/import")[1]
        self.assertEqual((r["added"], r["status"]["ready"]), (2, 2))
        # the CDN has nothing: installing must use the files given back
        self.call("POST", "/api/install-modpack", {"project_id": "pk"})
        self.assertIsNone(self.tasks.snapshot()["error"])
        pack = self.packs.list_packs(self.g / "game")[0]
        d = self.packs.pack_dir(self.g / "game", pack["folder"])
        self.assertEqual((d / "mods" / "big.jar").read_bytes(), b"BIG MOD")

    def test_play_plan_lists_game_files(self):
        from portablemc.download import DownloadEntry, DownloadList
        p = self.packs.create_pack(self.g / "game", "Survival+", "1.21.1", "fabric", "0.16.9")
        import packs_api
        packs_api.select(p["folder"])
        root = self.g

        class FakeVersion:
            def install(self, watcher=None):
                dl = DownloadList()
                dl.add(DownloadEntry("https://resources.download.minecraft.net/ab/abc", root / "x" / "abc", size=3, sha1=sha1(b"abc")))
                dl.add(DownloadEntry("https://piston-data.mojang.com/client.jar", root / "x" / "client.jar", size=4, sha1=sha1(b"jar!")))
                list(dl.download(4))
                return object()
        self.game.make_version = lambda pack, work_dir: FakeVersion()
        self.call("POST", "/api/elsewhere/play")
        self.assertIsNone(self.tasks.snapshot()["error"])
        st = self.call("GET", "/api/elsewhere")[1]
        self.assertEqual((st["title"], st["count"], st["size"]), ("Play Survival+", 2, 7))
        self.assertTrue(st["command"].startswith("curl.exe"))
