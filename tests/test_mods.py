import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from helpers import relay  # noqa: F401  (sets sys.path)
import mods

P = {"mc_version": "1.21.1", "loader": "fabric"}


def sha1(b):
    return hashlib.sha1(b).hexdigest()


def version(vid, pid, filename, content, deps=()):
    return {"id": vid, "project_id": pid, "version_number": vid,
            "files": [{"url": f"https://cdn.modrinth.com/{filename}", "filename": filename,
                       "primary": True, "hashes": {"sha1": sha1(content)}}],
            "dependencies": [{"project_id": d, "dependency_type": "required"} for d in deps]}


class FakeModrinth:
    """Stands in for RELAY.submit with a tiny in-memory Modrinth."""

    def __init__(self):
        self.files = {}         # cdn url -> bytes
        self.versions = {}      # project id -> [version, ...] newest first (for 1.21.1 fabric)
        self.titles = {}
        self.calls = []
        self.expect = (["fabric"], ["1.21.1"])

    def add(self, pid, title, vid, filename, content, deps=()):
        v = version(vid, pid, filename, content, deps)
        self.versions.setdefault(pid, []).insert(0, v)
        self.files[v["files"][0]["url"]] = content
        self.titles[pid] = title
        return v

    def _by_hash(self, h):
        for vs in self.versions.values():
            for v in vs:
                if v["files"][0]["hashes"]["sha1"] == h:
                    return v
        return None

    def __call__(self, method, url, headers, body, timeout=120):
        self.calls.append((method, url))
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        path = parts.path
        data = json.loads(body) if body else None
        if parts.netloc == "cdn.modrinth.com":
            return (200, {}, self.files[url]) if url in self.files else (404, {}, b"")
        if path == "/v2/version_files" and method == "POST":
            out = {h: self._by_hash(h) for h in data["hashes"] if self._by_hash(h)}
            return 200, {}, json.dumps(out).encode()
        if path == "/v2/version_files/update" and method == "POST":
            assert (data["loaders"], data["game_versions"]) == self.expect, (data, self.expect)
            out = {}
            for h in data["hashes"]:
                v = self._by_hash(h)
                if v:
                    out[h] = self.versions[v["project_id"]][0]
            return 200, {}, json.dumps(out).encode()
        if path == "/v2/projects":
            ids = json.loads(q["ids"])
            return 200, {}, json.dumps([{"id": i, "title": self.titles[i], "icon_url": None} for i in ids if i in self.titles]).encode()
        if path.startswith("/v2/project/") and path.endswith("/version"):
            pid = path.split("/")[3]
            assert (json.loads(q["loaders"]), json.loads(q["game_versions"])) == self.expect
            return 200, {}, json.dumps(self.versions.get(pid, [])).encode()
        if path == "/v2/search":
            facets = json.loads(q["facets"])
            assert [f"versions:{self.expect[1][0]}"] in facets and [f"categories:{self.expect[0][0]}"] in facets
            hits = [{"project_id": pid, "title": t, "description": "d", "icon_url": None}
                    for pid, t in self.titles.items() if q["query"].lower() in t.lower()]
            return 200, {}, json.dumps({"hits": hits}).encode()
        return 404, {}, b"{}"


class ModsTests(unittest.TestCase):

    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("api", "Fabric API", "api-1", "fabric-api-1.jar", b"API1")
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1", deps=["api"])

    def test_install_pulls_required_dependency(self):
        added = mods.install(self.dir, "sodium", **P)
        self.assertEqual(sorted(added), ["fabric-api-1.jar", "sodium-1.jar"])
        self.assertEqual((self.dir / "sodium-1.jar").read_bytes(), b"SO1")

    def test_install_twice_no_duplicates(self):
        mods.install(self.dir, "sodium", **P)
        self.assertEqual(mods.install(self.dir, "sodium", **P), [])
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["fabric-api-1.jar", "sodium-1.jar"])

    def test_install_dependency_cycle_terminates(self):
        self.mr.add("a", "A", "a1", "a.jar", b"A", deps=["b"])
        self.mr.add("b", "B", "b1", "b.jar", b"B", deps=["a"])
        self.assertEqual(sorted(mods.install(self.dir, "a", **P)), ["a.jar", "b.jar"])

    def test_install_without_compatible_version(self):
        self.mr.titles["old"] = "Old Mod"
        with self.assertRaises(mods.ModError) as cm:
            mods.install(self.dir, "old", **P)
        self.assertIn("1.21.1", str(cm.exception))

    def test_bad_hash_download_leaves_nothing(self):
        v = self.mr.versions["api"][0]
        self.mr.files[v["files"][0]["url"]] = b"tampered"
        with self.assertRaises(mods.ModError):
            mods.install(self.dir, "api", **P)
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_unsafe_filename_from_modrinth_rejected(self):
        self.mr.add("evil", "Evil", "e1", "../evil.jar", b"E")
        with self.assertRaises(mods.ModError):
            mods.install(self.dir, "evil", **P)
        self.assertFalse((self.dir.parent / "evil.jar").exists())

    def test_remove_rejects_traversal_and_non_jar(self):
        (self.dir / "x.txt").write_text("x")
        for bad in ["../x.jar", "x.txt", "sub/x.jar", "missing.jar", ""]:
            with self.assertRaises(ValueError, msg=bad):
                mods.remove(self.dir, bad)

    def test_remove_deletes_jar(self):
        mods.install(self.dir, "api", **P)
        mods.remove(self.dir, "fabric-api-1.jar")
        self.assertEqual(list(self.dir.iterdir()), [])

    def test_list_mods_marks_updates_and_unknown(self):
        mods.install(self.dir, "sodium", **P)
        (self.dir / "handmade.jar").write_bytes(b"HM")
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"SO2", deps=["api"])
        listed = {m["file"]: m for m in mods.list_mods(self.dir, **P)}
        self.assertEqual(listed["sodium-1.jar"]["title"], "Sodium")
        self.assertEqual(listed["sodium-1.jar"]["update"]["filename"], "sodium-2.jar")
        self.assertIsNone(listed["fabric-api-1.jar"]["update"])
        self.assertIsNone(listed["handmade.jar"]["project_id"])
        self.assertEqual(listed["handmade.jar"]["title"], "handmade.jar")

    def test_list_mods_empty_dir_makes_no_requests(self):
        self.assertEqual(mods.list_mods(self.dir, **P), [])
        self.assertEqual(mods.list_mods(self.dir / "does-not-exist", **P), [])
        self.assertEqual(self.mr.calls, [])

    def test_update_all_replaces_old_jar(self):
        mods.install(self.dir, "sodium", **P)
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"SO2", deps=["api"])
        self.assertEqual(mods.update_all(self.dir, **P), 1)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()), ["fabric-api-1.jar", "sodium-2.jar"])

    def test_search(self):
        hits = mods.search("sod", **P)
        self.assertEqual([h["project_id"] for h in hits], ["sodium"])


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live Modrinth test")
class LiveModsTests(unittest.TestCase):
    def test_search_sodium_live(self):
        import urllib.request
        def submit(method, url, headers, body, timeout=120):
            req = urllib.request.Request(url, body, headers, method=method)
            with urllib.request.urlopen(req) as r:
                return r.status, dict(r.headers), r.read()
        mods.SUBMIT = submit
        self.assertTrue(any(h["title"] == "Sodium" for h in mods.search("sodium", **P)))


if __name__ == "__main__":
    unittest.main()


class ModsApiTests(unittest.TestCase):

    def setUp(self):
        import server, mods_api, packs_api, packs
        self.server = server
        self.g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR = self.g
        packs_api.CONFIG_PATH = self.g / "config.json"
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1")
        self.packs, self.packs_api = packs, packs_api

    def select_new(self, mc="1.21.1", loader="fabric"):
        p = self.packs.create_pack(self.g, "P", mc, loader, "x")
        self.packs_api.select(p["folder"])
        return p

    def call(self, method, path, query=None, body=None):
        return self.server.API[(method, path)](query or {}, body or {})

    def test_install_then_list_then_search_marks_installed(self):
        p = self.select_new()
        self.assertEqual(self.call("POST", "/api/install", body={"project_id": "sodium"}), (200, {"added": ["sodium-1.jar"]}))
        self.assertTrue((self.g / "packs" / p["folder"] / "mods" / "sodium-1.jar").exists())
        status, listed = self.call("GET", "/api/mods")
        self.assertEqual([m["file"] for m in listed["mods"]], ["sodium-1.jar"])
        status, found = self.call("GET", "/api/search", {"q": "sod"})
        self.assertTrue(found["results"][0]["installed"])

    def test_pack_loader_and_version_used(self):
        self.select_new(mc="1.20.1", loader="neoforge")
        self.mr.expect = (["neoforge"], ["1.20.1"])
        status, found = self.call("GET", "/api/search", {"q": "sod"})
        self.assertEqual(status, 200)

    def test_no_pack_selected(self):
        for method, path, body in [("GET", "/api/mods", None), ("POST", "/api/install", {"project_id": "sodium"})]:
            status, body = self.call(method, path, body=body)
            self.assertEqual(status, 400)
            self.assertEqual(body["error"], "Create a modpack first")

    def test_errors_are_400_with_message(self):
        self.select_new()
        status, body = self.call("POST", "/api/remove", body={"file": "../x.jar"})
        self.assertEqual(status, 400)
        self.mr.titles["old"] = "Old"
        status, body = self.call("POST", "/api/install", body={"project_id": "old"})
        self.assertEqual(status, 400)
        self.assertIn("1.21.1", body["error"])


class ProgressTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("api", "Fabric API", "api-1", "fabric-api-1.jar", b"API1")
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1", deps=["api"])
        self.calls = []

    def cb(self, label, done, total):
        self.calls.append((label, done, total))

    def test_install_reports_each_file(self):
        mods.install(self.dir, "sodium", progress=self.cb, **P)
        self.assertEqual(self.calls[-1][1:], (2, 2))
        self.assertTrue(any("Fabric API" in c[0] or "fabric-api" in c[0] for c in self.calls))

    def test_update_all_reports_each_update(self):
        mods.install(self.dir, "sodium", **P)
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"SO2", deps=["api"])
        mods.update_all(self.dir, progress=self.cb, **P)
        self.assertEqual(self.calls[-1], ("Updating Sodium…", 1, 1))
