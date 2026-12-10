import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from helpers import relay  # noqa: F401  (sets sys.path)
import mods

P = {"mc_version": "1.21.1", "loader": "fabric"}


def sha1(b):
    return hashlib.sha1(b).hexdigest()


def version(vid, pid, filename, content, deps=(), loaders=("fabric",), game_versions=("1.21.1",)):
    return {"id": vid, "project_id": pid, "version_number": vid, "name": f"{pid} {vid}",
            "version_type": "beta" if "beta" in vid else "release", "date_published": "2026-11-01T00:00:00Z",
            "downloads": 5, "changelog": f"Changes in {vid}",
            "loaders": list(loaders), "game_versions": list(game_versions),
            "files": [{"url": f"https://cdn.modrinth.com/{filename}", "filename": filename, "size": len(content),
                       "primary": True, "hashes": {"sha1": sha1(content)}}],
            "dependencies": [{"project_id": d, "dependency_type": "required"} for d in deps]}


class FakeModrinth:
    """Stands in for RELAY.submit with a tiny in-memory Modrinth."""

    def __init__(self):
        import infocache
        infocache.clear()  # a new pretend Modrinth: forget answers from the last one
        self.files = {}         # cdn url -> bytes
        self.versions = {}      # project id -> [version, ...] newest first (for 1.21.1 fabric)
        self.titles = {}
        self.types = {}
        self.calls = []
        self.searches = []
        self.expect = (["fabric"], ["1.21.1"])

    def add(self, pid, title, vid, filename, content, deps=(), loaders=("fabric",), kind="mod",
            game_versions=("1.21.1",)):
        self.types[pid] = kind
        v = version(vid, pid, filename, content, deps, loaders, game_versions)
        v["name"] = f"{title} {vid}"
        self.versions.setdefault(pid, []).insert(0, v)
        self.files[v["files"][0]["url"]] = content
        v["files"][0].setdefault("size", len(content))  # as Modrinth lists it
        self.titles[pid] = title
        return v

    def _by_hash(self, h):
        for vs in self.versions.values():
            for v in vs:
                if v["files"][0]["hashes"]["sha1"] == h:
                    return v
        return None

    def __call__(self, method, url, headers, body, timeout=120, meter=None):
        res = self._answer(method, url, headers, body)
        if meter is not None:
            meter.finish(url, len(res[2]))
        return res

    def _answer(self, method, url, headers, body):
        self.calls.append((method, url))
        parts = urlsplit(url)
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        path = parts.path
        data = json.loads(body) if body else None
        if parts.netloc in ("cdn.modrinth.com", "github.com"):
            return (200, {}, self.files[url]) if url in self.files else (404, {}, b"")
        if path == "/v2/version_files" and method == "POST":
            out = {h: self._by_hash(h) for h in data["hashes"] if self._by_hash(h)}
            return 200, {}, json.dumps(out).encode()
        if path == "/v2/version_files/update" and method == "POST":
            if data["loaders"][0] in ("fabric", "neoforge", "forge"):
                assert (data["loaders"], data["game_versions"]) == self.expect, (data, self.expect)
            out = {}
            for h in data["hashes"]:
                v = self._by_hash(h)
                if v:
                    out[h] = self.versions[v["project_id"]][0]
            return 200, {}, json.dumps(out).encode()
        if path == "/v2/projects":
            ids = json.loads(q["ids"])
            return 200, {}, json.dumps([{"id": i, "slug": i, "title": self.titles[i], "icon_url": None,
                                         "loaders": sorted({l for v in self.versions.get(i, []) for l in v["loaders"]})}
                                        for i in ids if i in self.titles]).encode()
        if path.startswith("/v2/project/") and path.endswith("/version"):
            pid = path.split("/")[3]
            if "loaders" not in q:  # unfiltered (modpacks)
                return 200, {}, json.dumps(self.versions.get(pid, [])).encode()
            want_l, want_v = set(json.loads(q["loaders"])), json.loads(q["game_versions"])[0]
            found = [v for v in self.versions.get(pid, []) if want_l & set(v["loaders"]) and want_v in v["game_versions"]]
            return 200, {}, json.dumps(found).encode()
        if path.startswith("/v2/project/") and path.endswith("/members"):
            return 200, {}, json.dumps([{"role": "Owner", "user": {"username": "alice"}}]).encode()
        if path.startswith("/v2/project/"):
            pid = path.split("/")[3]
            if pid not in self.titles:
                return 404, {}, b"{}"
            vs = self.versions.get(pid, [])
            return 200, {}, json.dumps({"id": pid, "slug": pid, "title": self.titles[pid], "description": "short",
                                        "body": "# Hello\n**bold**", "project_type": self.types.get(pid, "mod"),
                                        "downloads": 10, "followers": 2, "updated": "2026-11-01T00:00:00Z",
                                        "icon_url": None, "gallery": [], "categories": ["utility"],
                                        "loaders": sorted({l for v in vs for l in v["loaders"]}),
                                        "game_versions": sorted({g for v in vs for g in v["game_versions"]}),
                                        "source_url": "https://github.com/x", "issues_url": None, "wiki_url": None,
                                        "discord_url": None, "license": {"id": "MIT"}}).encode()
        if path.startswith("/v2/version/"):
            vid = path.split("/")[3]
            for vs in self.versions.values():
                for v in vs:
                    if v["id"] == vid:
                        return 200, {}, json.dumps(v).encode()
            return 404, {}, b"{}"
        if path == "/v2/tag/category":
            return 200, {}, json.dumps([{"name": "optimization", "project_type": "mod", "header": "categories"},
                                        {"name": "fabric", "project_type": "mod", "header": "loaders"},
                                        {"name": "16x", "project_type": "resourcepack", "header": "resolutions"},
                                        {"name": "adventure", "project_type": "modpack", "header": "categories"}]).encode()
        if path == "/v2/search":
            facets = json.loads(q["facets"])
            self.searches.append(dict(q, facets=facets))
            kind = next(f[0].split(":", 1)[1] for f in facets if f[0].startswith("project_type:"))
            if kind != "modpack":
                assert [f"versions:{self.expect[1][0]}"] in facets
            if kind == "mod":
                assert [f"categories:{self.expect[0][0]}"] in facets
            hits = [{"project_id": pid, "title": t, "description": "d", "icon_url": None, "downloads": 5, "follows": 1}
                    for pid, t in self.titles.items()
                    if q.get("query", "").lower() in t.lower() and self.types.get(pid) == kind]
            off, lim = int(q.get("offset", 0)), int(q.get("limit", 20))
            return 200, {}, json.dumps({"hits": hits[off:off + lim], "total_hits": len(hits), "offset": off}).encode()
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

    def test_update_brings_mods_the_new_version_needs(self):
        """Like a fresh install: a new version that needs another mod gets it (and what that needs)."""
        mods.install(self.dir, "sodium", **P)  # (sodium 1 needs fabric-api)
        self.mr.add("deeper", "Deeper", "de-1", "deeper-1.jar", b"DE")
        self.mr.add("newdep", "New Dep", "nd-1", "newdep-1.jar", b"ND", deps=["deeper"])
        self.mr.add("offdep", "Off Dep", "od-1", "offdep-1.jar", b"OD")
        mods.install(self.dir, "offdep", **P)
        (self.dir / "offdep-1.jar").rename(self.dir / "offdep-1.jar.disabled")  # turned off on purpose
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"SO2", deps=["api", "newdep", "offdep"])
        listed = {m["file"]: m for m in mods.list_mods(self.dir, **P)}
        self.assertEqual(listed["sodium-1.jar"]["update"]["requires"], ["api", "newdep", "offdep"])
        seen = []
        self.assertEqual(mods.update_all(self.dir, progress=lambda *a: seen.append(a[0]), **P), 1)
        self.assertEqual(sorted(p.name for p in self.dir.iterdir()),
                         ["deeper-1.jar", "fabric-api-1.jar", "newdep-1.jar", "offdep-1.jar.disabled", "sodium-2.jar"],
                         "new needs added; what you have (even turned off) left alone")
        self.assertTrue(any("needs" in s for s in seen), "the bar says what's being added")
        self.assertEqual(mods.update_all(self.dir, **P), 0, "nothing left to do")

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



class LiveQueueTests(unittest.TestCase):
    """The queue with real background threads and jobs that take a while."""

    def setUp(self):
        import mods_api, tasks, server, threading
        self.mods_api, self.tasks, self.server, self.threading = mods_api, tasks, server, threading
        mods_api.RUN = lambda fn: threading.Thread(target=fn, daemon=True).start()
        tasks.finish()
        mods_api.QUEUE.clear(); mods_api.FAILED.clear(); mods_api.PAUSE["reason"] = None
        relay.RELAY.reset_cancel()
        self.log = []

    def tearDown(self):
        self.call("/api/queue/clear")
        self.wait(lambda: self.mods_api._running[0] is None)
        self.mods_api.RUN = lambda fn: fn()
        self.mods_api.FAILED.clear(); self.mods_api.PAUSE["reason"] = None
        relay.RELAY.reset_cancel()

    def job(self, name, steps=40):
        """A pretend download: `steps` small steps; a Stop makes it fail like a download would."""
        def work(progress):
            start = len([l for l in self.log if l == f"{name} step"])
            for n in range(start, steps):
                if relay.RELAY.cancelled("content"):
                    raise relay.RelayError("Stopped")
                time.sleep(0.01)
                self.log.append(f"{name} step")
                progress(f"{name}", n + 1, steps)
            self.log.append(f"{name} done")
        return work

    def wait(self, cond, timeout=5):
        end = time.time() + timeout
        while time.time() < end:
            if cond():
                return
            time.sleep(0.01)
        self.fail("timed out")

    def call(self, path, body=None):
        return self.server.API[("POST" if path != "/api/queue" else "GET", path)]({}, body or {})[1]

    def test_stop_keeps_the_running_job_at_the_front(self):
        bg = self.mods_api._background
        bg("A", self.job("A"))
        bg("B", self.job("B", 5))
        self.wait(lambda: self.log.count("A step") > 3)
        q = self.call("/api/queue/stop")
        self.wait(lambda: not self.tasks.TASK["active"])
        q = self.call("/api/queue")
        self.assertEqual([i["label"] for i in q["items"]], ["A", "B"], "A is still first after Stop")
        self.assertEqual(q["paused"], "stopped")
        self.assertGreater(q["items"][0]["progress"]["done"], 3, "its progress is kept")
        self.call("/api/queue/resume")
        self.wait(lambda: "B done" in self.log)
        self.assertLess(self.log.index("A done"), self.log.index("B done"), "A finished first, then B")
        self.assertEqual(self.call("/api/queue")["items"], [])

    def test_stop_shows_paused_and_stopping_straight_away(self):
        bg = self.mods_api._background
        gate = self.threading.Event()
        self.addCleanup(gate.set)
        def slow(progress):
            gate.wait(5)  # a step that can't notice the Stop until it ends
            if relay.RELAY.cancelled("content"):
                raise relay.RelayError("Stopped")
        bg("A", slow)
        self.wait(lambda: self.mods_api._running[0] is not None)
        self.call("/api/queue/stop")
        q = self.call("/api/queue")
        self.assertEqual((q["paused"], q["stopping"]), ("stopped", True), "paused at once, while it finishes the step")
        gate.set()
        self.wait(lambda: not self.tasks.TASK["active"])
        q = self.call("/api/queue")
        self.assertEqual(([i["label"] for i in q["items"]], q["paused"], q["stopping"]), (["A"], "stopped", False))

    def test_a_job_that_finishes_despite_stop_counts_as_done(self):
        bg = self.mods_api._background
        gate = self.threading.Event()
        self.addCleanup(gate.set)
        bg("A", lambda progress: gate.wait(5))  # never checks for Stop: it just finishes
        self.wait(lambda: self.mods_api._running[0] is not None)
        self.call("/api/queue/stop")
        gate.set()
        self.wait(lambda: not self.tasks.TASK["active"])
        q = self.call("/api/queue")
        self.assertEqual((q["items"], q["paused"]), ([], None), "nothing left, so nothing is paused")

    def test_paused_queue_with_a_new_job_is_not_stopping(self):
        bg = self.mods_api._background
        bg("A", self.job("A"))
        self.wait(lambda: self.log.count("A step") > 2)
        self.call("/api/queue/stop")
        self.wait(lambda: not self.tasks.TASK["active"])
        gate = self.threading.Event()
        self.addCleanup(gate.set)
        bg("Import", lambda progress: gate.wait(5))
        self.wait(lambda: self.tasks.TASK["active"])
        self.assertFalse(self.call("/api/queue")["stopping"])
        gate.set()

    def test_moving_a_job_in_front_pauses_the_running_one(self):
        bg = self.mods_api._background
        bg("A", self.job("A"))
        bg("B", self.job("B", 5))
        self.wait(lambda: self.log.count("A step") > 3)
        b = self.call("/api/queue")["items"][1]
        self.call("/api/queue/move", {"id": b["id"], "to": 0})
        self.wait(lambda: "B done" in self.log)
        q = self.call("/api/queue")
        self.assertEqual(q["paused"], None)
        self.wait(lambda: "A done" in self.log)
        before_b = self.log[:self.log.index("B step")].count("A step")
        self.assertEqual(self.log.count("A step"), 40, "A carried on where it was, it didn't start over")
        self.assertGreater(before_b, 3)

    def test_new_job_runs_even_when_the_queue_is_paused(self):
        bg = self.mods_api._background
        bg("A", self.job("A"))
        self.wait(lambda: self.log.count("A step") > 2)
        self.call("/api/queue/stop")
        self.wait(lambda: not self.tasks.TASK["active"])
        status, body = bg("Import", self.job("Import", 3))
        self.assertEqual(body, {"started": True}, "something you just asked for doesn't silently wait")
        self.wait(lambda: "Import done" in self.log)
        self.wait(lambda: not self.tasks.TASK["active"])
        q = self.call("/api/queue")
        self.assertEqual(([i["label"] for i in q["items"]], q["paused"]), (["A"], "stopped"), "A stays paused")
        self.assertNotIn("A done", self.log)

    def test_removing_the_running_job_moves_on(self):
        bg = self.mods_api._background
        bg("A", self.job("A"))
        bg("B", self.job("B", 3))
        self.wait(lambda: self.log.count("A step") > 2)
        a = self.call("/api/queue")["items"][0]
        self.assertTrue(a["running"])
        self.call("/api/queue/remove", {"id": a["id"]})
        self.wait(lambda: "B done" in self.log)
        self.assertNotIn("A done", self.log)

    def test_removing_the_only_running_job_never_counts_below_zero(self):
        bg = self.mods_api._background
        gate = self.threading.Event()
        self.addCleanup(gate.set)
        bg("A", lambda progress: gate.wait(5))  # still winding down after it's removed
        self.wait(lambda: self.mods_api._running[0] is not None)
        a = self.call("/api/queue")["items"][0]
        self.call("/api/queue/remove", {"id": a["id"]})
        self.assertEqual(self.mods_api._queue_state()["count"], 0)
        gate.set()
        self.wait(lambda: self.mods_api._running[0] is None)
        self.assertEqual(self.mods_api._queue_state()["count"], 0)


if __name__ == "__main__":
    unittest.main()


class ModsApiTests(unittest.TestCase):

    def setUp(self):
        import server, mods_api, packs_api, packs, tasks
        self.server, self.mods_api, self.tasks = server, mods_api, tasks
        self.g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR = self.g
        packs_api.CONFIG_PATH = self.g / "config.json"
        mods_api.RUN = lambda fn: fn()  # background work runs inline in tests
        __import__('helpers').reset_queue()
        tasks.finish()
        mods_api.QUEUE.clear(); mods_api.FAILED.clear(); mods_api.PAUSE["reason"] = None
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1")
        self.mr.add("veins", "Veins DP", "v1", "veins.zip", b"V", loaders=("datapack",), kind="datapack")
        self.packs, self.packs_api = packs, packs_api

    def select_new(self, mc="1.21.1", loader="fabric"):
        p = self.packs.create_pack(self.g, "P", mc, loader, "x")
        self.packs_api.select(p["folder"])
        return p

    def call(self, method, path, query=None, body=None):
        return self.server.API[(method, path)](query or {}, body or {})

    def test_install_runs_as_task_then_lists_and_browse_marks_installed(self):
        p = self.select_new()
        self.assertEqual(self.call("POST", "/api/install", body={"kind": "mod", "project_id": "sodium"}), (200, {"started": True}))
        t = self.tasks.snapshot()
        self.assertEqual((t["active"], t["error"], t["done"], t["total"]), (False, None, 1, 1))
        self.assertTrue((self.g / "packs" / p["folder"] / "mods" / "sodium-1.jar").exists())
        status, listed = self.call("GET", "/api/installed", {"kind": "mod"})
        self.assertEqual([m["file"] for m in listed["items"]], ["sodium-1.jar"])
        status, found = self.call("GET", "/api/browse", {"kind": "mod", "q": "sod", "page": "1", "sort": "downloads"})
        self.assertTrue(found["hits"][0]["installed"])
        self.assertEqual((found["page"], found["pages"]), (1, 1))

    def test_second_download_waits_in_the_queue(self):
        p = self.select_new()
        self.mr.add("iris", "Iris", "i1", "iris.jar", b"I")
        self.mr.add("lith", "Lithium", "l1", "lithium.jar", b"L")
        with self.mods_api._qlock:  # something else is "running", so the installs line up first
            self.mods_api._running[0] = {"id": "busy"}
            for pid, title in (("sodium", "Sodium"), ("iris", "Iris"), ("lith", "Lithium")):
                status, body = self.call("POST", "/api/install", body={"kind": "mod", "project_id": pid, "title": title})
                self.assertEqual((status, body["queued"]), (200, True))
        q = self.call("GET", "/api/queue")[1]
        self.assertEqual([i["label"] for i in q["items"]], ["Install Sodium into P", "Install Iris into P", "Install Lithium into P"])
        self.call("POST", "/api/queue/move", body={"id": q["items"][2]["id"], "to": 0})
        self.call("POST", "/api/queue/remove", body={"id": q["items"][0]["id"]})  # Sodium
        self.mods_api._running[0] = None  # the other one finished
        self.call("POST", "/api/queue/resume")  # runs inline here, in order
        mods_dir = self.g / "packs" / p["folder"] / "mods"
        self.assertEqual(sorted(x.name for x in mods_dir.iterdir()), ["iris.jar", "lithium.jar"])
        self.assertEqual(self.call("GET", "/api/queue")[1]["items"], [])

    def test_categories_and_category_filter(self):
        self.select_new()
        mods._CATEGORIES.clear()
        self.assertEqual(self.call("GET", "/api/categories", {"kind": "datapack"})[1],
                         {"categories": [{"name": "optimization", "header": "categories"}]})
        self.assertEqual([c["name"] for c in self.call("GET", "/api/categories", {"kind": "resourcepack"})[1]["categories"]], ["16x"])
        self.call("GET", "/api/browse", {"kind": "mod", "q": "", "category": "optimization"})
        self.assertIn(["categories:optimization"], self.mr.searches[-1]["facets"])
        mods._CATEGORIES.clear()

    def test_mod_sets_save_and_apply(self):
        p = self.select_new()
        m = self.g / "packs" / p["folder"] / "mods"
        for n in ("sodium.jar", "iris.jar", "lithium.jar"):
            (m / n).write_bytes(n.encode())
        self.assertEqual(self.call("GET", "/api/mod-sets")[1], {"sets": [], "active": None})
        self.call("POST", "/api/mod-sets/save", body={"name": "Everything"})
        self.call("POST", "/api/toggle", body={"file": "iris.jar"})
        status, r = self.call("POST", "/api/mod-sets/save", body={"name": "No shaders"})
        self.assertEqual((status, r["active"]), (200, "No shaders"))
        r = self.call("POST", "/api/mod-sets/apply", body={"name": "Everything"})[1]
        self.assertEqual((r["active"], r["changed"]), ("Everything", 1))
        self.assertTrue((m / "iris.jar").exists())
        (m / "newmod.jar").write_bytes(b"N")  # added later: stays on
        self.call("POST", "/api/mod-sets/apply", body={"name": "No shaders"})
        self.assertEqual(sorted(x.name for x in m.iterdir()), ["iris.jar.disabled", "lithium.jar", "newmod.jar", "sodium.jar"])
        self.assertEqual(self.call("POST", "/api/mod-sets/apply", body={"name": "nope"})[0], 400)
        self.assertEqual(self.call("POST", "/api/mod-sets/delete", body={"name": "Everything"})[1]["sets"], ["No shaders"])

    def test_bulk_off_on_remove_and_update_selected(self):
        p = self.select_new()
        m = self.g / "packs" / p["folder"] / "mods"
        for n in ("a.jar", "b.jar", "c.jar"):
            (m / n).write_bytes(n.encode())
        r = self.call("POST", "/api/bulk", body={"kind": "mod", "action": "off", "items": [{"file": "a.jar"}, {"file": "b.jar"}]})
        self.assertEqual(r, (200, {"done": 2, "skipped": []}))
        self.call("POST", "/api/bulk", body={"kind": "mod", "action": "on", "items": [{"file": "a.jar.disabled"}]})
        self.call("POST", "/api/bulk", body={"kind": "mod", "action": "remove", "items": [{"file": "b.jar.disabled"}, {"file": "c.jar"}]})
        self.assertEqual([x.name for x in m.iterdir()], ["a.jar"])
        self.assertEqual(self.call("POST", "/api/bulk", body={"kind": "shader", "action": "off", "items": []})[0], 400)
        # update only the ticked mod
        old1 = self.mr.add("lith", "Lithium", "l1", "lithium-1.jar", b"L1")
        self.mr.add("iris", "Iris", "i1", "iris-1.jar", b"I1")
        (m / "lithium-1.jar").write_bytes(b"L1")
        (m / "iris-1.jar").write_bytes(b"I1")
        self.mr.add("lith", "Lithium", "l2", "lithium-2.jar", b"L2")
        self.mr.add("iris", "Iris", "i2", "iris-2.jar", b"I2")
        self.call("POST", "/api/update-all", body={"kind": "mod", "files": ["lithium-1.jar"]})
        self.assertEqual(sorted(x.name for x in m.iterdir()), ["a.jar", "iris-1.jar", "lithium-2.jar"])

    def test_updating_one_mod_is_named_in_the_queue(self):
        self.select_new()
        with self.mods_api._qlock:
            self.mods_api._running[0] = {"id": "busy"}
            self.call("POST", "/api/update-all", body={"kind": "mod", "files": ["sodium-1.jar"], "title": "Sodium"})
            self.call("POST", "/api/update-all", body={"kind": "mod", "files": ["a.jar", "b.jar"], "title": "A"})
            self.call("POST", "/api/update-all", body={"kind": "mod"})
            labels = [q["label"] for q in self.mods_api.QUEUE if q is not self.mods_api._running[0]]
        self.mods_api._running[0] = None
        self.call("POST", "/api/queue/clear")
        self.assertEqual(labels, ["Update Sodium in P", "Update 2 selected in P", "Update all in P"])

    def test_failures_are_listed(self):
        self.select_new()
        with self.mods_api._qlock:
            self.mods_api._running[0] = {"id": "busy"}
            self.call("POST", "/api/install", body={"kind": "mod", "project_id": "nope", "title": "Missing"})
            self.call("POST", "/api/install", body={"kind": "mod", "project_id": "sodium", "title": "Sodium"})
        self.mods_api._running[0] = None
        q = self.call("POST", "/api/queue/resume")[1]
        self.assertEqual((q["paused"], q["items"]), (None, []))
        self.assertEqual([f["label"] for f in q["failed"]], ["Install Missing into P"])


    def test_datapack_needing_world_reported_on_task(self):
        p = self.select_new()
        (self.g / "packs" / p["folder"] / "saves" / "W1").mkdir(parents=True)
        self.call("POST", "/api/install", body={"kind": "datapack", "project_id": "veins", "target": "world"})
        t = self.tasks.snapshot()
        self.assertEqual((t["error"], t.get("needs_world")), (None, {"project_id": "veins", "worlds": ["W1"], "again": None}))
        self.call("POST", "/api/install", body={"kind": "datapack", "project_id": "veins", "world": "W1"})
        self.assertTrue((self.g / "packs" / p["folder"] / "saves" / "W1" / "datapacks" / "veins.zip").exists())
        self.assertIsNone(self.tasks.snapshot().get("needs_world"))

    def test_pack_loader_and_version_used(self):
        self.select_new(mc="1.20.1", loader="neoforge")
        self.mr.expect = (["neoforge"], ["1.20.1"])
        status, found = self.call("GET", "/api/browse", {"kind": "mod", "q": "sod"})
        self.assertEqual(status, 200)

    def test_no_pack_selected(self):
        for method, path, body in [("GET", "/api/installed", None), ("POST", "/api/install", {"kind": "mod", "project_id": "sodium"})]:
            status, body = self.call(method, path, body=body)
            self.assertEqual(status, 400)
            self.assertEqual(body["error"], "Create a modpack first")

    def test_errors(self):
        self.select_new()
        status, body = self.call("POST", "/api/remove", body={"kind": "mod", "file": "../x.jar"})
        self.assertEqual(status, 400)
        self.mr.titles["old"] = "Old"
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "old"})
        self.assertIn("1.21.1", self.tasks.snapshot()["error"])
        status, body = self.call("GET", "/api/installed", {"kind": "weird"})
        self.assertEqual(status, 400)

    def test_state_includes_task(self):
        state = {}
        for provider in self.server.STATE_PROVIDERS:
            state.update(provider())
        self.assertIn("task", state)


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


class ContentKindTests(unittest.TestCase):
    """Resource packs, shaders, data packs; browsing with pages."""

    def setUp(self):
        self.pack = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("fa", "Faithful", "fa1", "faithful.zip", b"F", loaders=("minecraft",), kind="resourcepack")
        self.mr.add("bsl", "BSL Shaders", "b1", "bsl.zip", b"B", loaders=("iris", "optifine"), kind="shader")
        self.mr.add("terra", "Terralith", "t1", "terralith.jar", b"T", loaders=("datapack", "fabric", "neoforge"), kind="datapack")
        self.mr.add("veins", "Veins DP", "v1", "veins.zip", b"V", loaders=("datapack",), kind="datapack")
        self.mr.add("paxi", "Paxi", "px1", "paxi.jar", b"PX", loaders=("fabric", "neoforge", "forge"))
        self.mr.add("iris", "Iris Shaders", "i1", "iris.jar", b"I", loaders=("fabric", "neoforge"))
        self.mr.add("oculus", "Oculus", "o1", "oculus.jar", b"O", loaders=("forge",))

    def inst(self, pid, kind, **kw):
        return mods.install_content(self.pack, pid, kind=kind, **dict(P, **kw))

    def test_resourcepack_and_shader_folders(self):
        self.assertEqual(self.inst("fa", "resourcepack")["added"], ["faithful.zip"])
        self.assertTrue((self.pack / "resourcepacks" / "faithful.zip").is_file())
        self.inst("bsl", "shader")
        self.assertTrue((self.pack / "shaderpacks" / "bsl.zip").is_file())

    def test_datapacks_go_into_one_world_never_mods_or_paxi(self):
        """Data packs are added to each world separately (modded packs too): no Paxi, no mod version."""
        with self.assertRaises(mods.NeedsWorld) as cm:
            self.inst("terra", "datapack", target="world")  # (Terralith also has a mod version: not used)
        self.assertEqual(cm.exception.worlds, [], "no worlds yet")
        (self.pack / "saves" / "My World").mkdir(parents=True)
        with self.assertRaises(mods.NeedsWorld) as cm:
            self.inst("veins", "datapack", target="world")
        self.assertEqual(cm.exception.worlds, ["My World"])
        r = self.inst("veins", "datapack", world="My World")
        self.assertEqual(r["where"], "world")
        self.assertTrue((self.pack / "saves" / "My World" / "datapacks" / "veins.zip").is_file())
        with self.assertRaises(ValueError):
            self.inst("veins", "datapack", world="../x")
        r = self.inst("terra", "datapack")  # "Use in a new world"
        self.assertEqual(r["where"], "new-world")
        self.assertTrue((self.pack / mods.NEW_WORLD_FOLDER / "terralith.jar").is_file())
        self.assertFalse((self.pack / "mods").exists() and any((self.pack / "mods").iterdir()), "nothing in mods (no Paxi)")
        self.assertFalse((self.pack / "config" / "paxi").exists())
        self.assertEqual([f["filename"] for f in mods.plan_content(self.pack, "veins", kind="datapack", **P)], ["veins.zip"],
                         "Download elsewhere: just the data pack")
        self.assertEqual(mods.installed_project_ids(self.pack, kind="datapack", loader="fabric"), {"veins", "terra"},
                         "in a world or kept for a new one both count as installed")

    def test_old_paxi_datapacks_are_still_listed_and_removable(self):
        d = self.pack / "config" / "paxi" / "datapacks"
        d.mkdir(parents=True)
        (d / "veins.zip").write_bytes(b"V")
        items = mods.list_installed(self.pack, kind="datapack", **P)
        self.assertEqual([(m["title"], m.get("paxi")) for m in items], [("Veins DP", True)])
        self.assertEqual([m.get("paxi") for m in mods.list_local(self.pack, kind="datapack", loader="fabric")], [True])
        mods.remove_content(self.pack, "veins.zip", kind="datapack", loader="fabric")
        self.assertFalse((d / "veins.zip").exists())

    def test_world_datapacks_are_listed_and_removable(self):
        d = self.pack / "saves" / "My World" / "datapacks"
        d.mkdir(parents=True)
        (d / "veins.zip").write_bytes(b"V")
        items = mods.list_installed(self.pack, kind="datapack", **P)
        self.assertEqual([(m["title"], m.get("world")) for m in items], [("Veins DP", "My World")])
        self.assertIsNone(items[0]["update"])
        local = mods.list_local(self.pack, kind="datapack", loader="fabric")
        self.assertEqual([(m["file"], m.get("world")) for m in local], [("veins.zip", "My World")])
        with self.assertRaises(ValueError):
            mods.remove_content(self.pack, "veins.zip", kind="datapack", loader="fabric", world="..")
        mods.remove_content(self.pack, "veins.zip", kind="datapack", loader="fabric", world="My World")
        self.assertFalse((d / "veins.zip").exists())

    def test_shader_check_reports_network_trouble(self):
        real = self.mr._answer
        self.mr._answer = lambda *a: (503, {}, b"")
        try:
            with self.assertRaises(mods.ModError):
                mods.shader_support(self.pack, **P)
        finally:
            self.mr._answer = real
        self.assertEqual(mods.shader_support(self.pack, **P), {"installed": False, "mod": "iris"})

    def test_same_mod_twice_shows_both_files(self):
        m = self.pack / "mods"
        m.mkdir()
        (m / "iris.jar").write_bytes(b"I")
        (m / "iris-copy.jar.disabled").write_bytes(b"I")
        items = mods.list_mods(m, **P)
        self.assertEqual(sorted((x["file"], x["disabled"]) for x in items),
                         [("iris-copy.jar.disabled", True), ("iris.jar", False)])

    def test_shader_support(self):
        self.assertEqual(mods.shader_support(self.pack, **P), {"installed": False, "mod": "iris"})
        self.assertEqual(mods.shader_support(self.pack, mc_version="1.21.1", loader="forge")["mod"], "oculus")
        del self.mr.versions["oculus"]
        self.assertIsNone(mods.shader_support(self.pack, mc_version="1.21.1", loader="forge")["mod"])
        mods.install(self.pack / "mods", "iris", **P)
        self.assertTrue(mods.shader_support(self.pack, **P)["installed"])

    def test_browse_pages_and_sort(self):
        for i in range(45):
            self.mr.add(f"m{i}", f"Mod {i}", f"m{i}v", f"m{i}.jar", b"x")
        r = mods.browse("", kind="mod", page=3, sort="follows", **P)
        self.assertEqual((r["page"], r["pages"], r["total"], len(r["hits"])), (3, 3, 48, 8))  # 45 + paxi, iris, oculus
        q = self.mr.searches[-1]
        self.assertEqual((q["index"], q["offset"], q["limit"]), ("follows", "40", "20"))
        self.assertIn(["project_type:mod"], q["facets"])
        r = mods.browse("", kind="resourcepack", **P)
        self.assertEqual([h["title"] for h in r["hits"]], ["Faithful"])
        self.assertNotIn(["categories:fabric"], self.mr.searches[-1]["facets"])

    def test_list_and_remove_per_kind(self):
        self.inst("fa", "resourcepack")
        listed = mods.list_installed(self.pack, kind="resourcepack", **P)
        self.assertEqual([(m["file"], m["title"]) for m in listed], [("faithful.zip", "Faithful")])
        mods.remove_content(self.pack, "faithful.zip", kind="resourcepack")
        self.assertEqual(mods.list_installed(self.pack, kind="resourcepack", **P), [])
        with self.assertRaises(ValueError):
            mods.remove_content(self.pack, "../mods/x.jar", kind="shader")


class FinalReviewApiTests(ModsApiTests):
    def test_task_sequence_increases(self):
        import tasks
        tasks.finish()
        a = tasks.snapshot()["seq"]
        tasks.start("x", 1)
        tasks.finish("err")
        self.assertEqual(tasks.snapshot()["seq"], a + 1)

    def test_dismiss_and_pack_switch_clear_world_prompt(self):
        p = self.select_new()
        (self.g / "packs" / p["folder"] / "saves" / "W1").mkdir(parents=True)
        self.call("POST", "/api/install", body={"kind": "datapack", "project_id": "veins", "target": "world"})
        self.assertIsNotNone(self.tasks.snapshot().get("needs_world"))
        self.assertEqual(self.call("POST", "/api/task/dismiss")[0], 200)
        self.assertIsNone(self.tasks.snapshot().get("needs_world"))
        self.call("POST", "/api/install", body={"kind": "datapack", "project_id": "veins", "target": "world"})
        q = self.packs.create_pack(self.g, "Q", "1.21.1", "fabric", "x")
        self.call("POST", "/api/packs/select", body={"folder": q["folder"]})
        self.assertIsNone(self.tasks.snapshot().get("needs_world"))

    def test_delete_refused_while_download_runs(self):
        p = self.select_new()
        self.tasks.start("busy", 1)
        try:
            status, body = self.call("POST", "/api/packs/delete", body={"folder": p["folder"]})
        finally:
            self.tasks.finish()
        self.assertEqual(status, 400)
        self.assertIn("download", body["error"])


class ByteProgressTests(ModsApiTests):
    def test_content_task_reports_bytes(self):
        self.select_new()
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "sodium"})
        b = self.tasks.snapshot()["bytes"]
        self.assertEqual(b["done"], 3)  # b"SO1"
        self.assertEqual(b["total"], 3)


class VanillaContentTests(unittest.TestCase):
    V = {"mc_version": "1.21.1", "loader": "vanilla"}

    def setUp(self):
        self.pack = Path(tempfile.mkdtemp())
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("terra", "Terralith", "t1", "terralith.zip", b"T", loaders=("datapack", "fabric"), kind="datapack")
        self.mr.add("nofog", "No Fog", "nf1", "nofog.zip", b"NF", loaders=("minecraft", "vanilla"), kind="shader")
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1")

    def test_datapack_defaults_to_new_world_folder(self):
        r = mods.install_content(self.pack, "terra", kind="datapack", **self.V)
        self.assertEqual(r["where"], "new-world")
        self.assertTrue((self.pack / "new-world-datapacks" / "terralith.zip").is_file())
        self.assertFalse((self.pack / "mods").exists())
        listed = mods.list_installed(self.pack, kind="datapack", **self.V)
        self.assertEqual([m["file"] for m in listed], ["terralith.zip"])
        self.assertIn("terra", mods.installed_project_ids(self.pack, kind="datapack", loader="vanilla"))
        mods.remove_content(self.pack, "terralith.zip", kind="datapack", loader="vanilla")
        self.assertEqual(mods.list_installed(self.pack, kind="datapack", **self.V), [])

    def test_datapack_into_existing_world(self):
        with self.assertRaises(mods.NeedsWorld):
            mods.install_content(self.pack, "terra", kind="datapack", target="world", **self.V)
        (self.pack / "saves" / "W").mkdir(parents=True)
        r = mods.install_content(self.pack, "terra", kind="datapack", target="world", world="W", **self.V)
        self.assertEqual(r["where"], "world")
        self.assertTrue((self.pack / "saves" / "W" / "datapacks" / "terralith.zip").is_file())

    def test_no_mods_in_vanilla(self):
        with self.assertRaises(mods.ModError) as cm:
            mods.install_content(self.pack, "sodium", kind="mod", **self.V)
        self.assertIn("can't have mods", str(cm.exception))

    def test_vanilla_shaders_are_resource_packs(self):
        r = mods.install_content(self.pack, "nofog", kind="shader", **self.V)
        self.assertTrue((self.pack / "resourcepacks" / "nofog.zip").is_file())
        mods.browse("", kind="shader", **self.V)
        self.assertIn(["categories:vanilla"], self.mr.searches[-1]["facets"])
        self.assertEqual(mods.shader_support(self.pack, **self.V), {"installed": True, "mod": None, "vanilla": True})

    def test_browse_flags_worldgen(self):
        self.mr.types["terra"] = "datapack"
        orig = self.mr._answer

        def answer(method, url, headers, body):
            status, h, data = orig(method, url, headers, body)
            if "/v2/search" in url:
                d = json.loads(data)
                for hit in d["hits"]:
                    hit["categories"] = ["worldgen"] if hit["project_id"] == "terra" else []
                data = json.dumps(d).encode()
            return status, h, data
        self.mr._answer = answer
        hits = mods.browse("", kind="datapack", **self.V)["hits"]
        self.assertTrue(hits[0]["worldgen"])


class VanillaApiTests(ModsApiTests):
    def test_vanilla_datapack_routes(self):
        p = self.select_new(loader="vanilla")
        d = self.g / "packs" / p["folder"]
        self.call("POST", "/api/install", body={"kind": "datapack", "project_id": "veins", "target": "new"})
        self.assertTrue((d / "new-world-datapacks" / "veins.zip").is_file())
        status, listed = self.call("GET", "/api/installed", {"kind": "datapack"})
        self.assertEqual([m["file"] for m in listed["items"]], ["veins.zip"])
        status, _ = self.call("POST", "/api/remove", body={"kind": "datapack", "file": "veins.zip"})
        self.assertEqual(status, 200)
        self.assertFalse((d / "new-world-datapacks" / "veins.zip").exists())
        (d / "saves" / "W").mkdir(parents=True)
        self.call("POST", "/api/install", body={"kind": "datapack", "project_id": "veins", "target": "world"})
        self.assertEqual(self.tasks.snapshot()["needs_world"]["worlds"], ["W"])

    def test_open_new_world_folder(self):
        p = self.select_new(loader="vanilla")
        opened = []
        self.mods_api.OPEN_FOLDER = lambda path: opened.append(path)
        status, _ = self.call("POST", "/api/open-folder", body={"which": "new-world-datapacks"})
        self.assertEqual(status, 200)
        self.assertEqual(opened, [self.g / "packs" / p["folder"] / "new-world-datapacks"])
        self.assertTrue(opened[0].is_dir())
        status, _ = self.call("POST", "/api/open-folder", body={"which": "../.."})
        self.assertEqual(status, 400)


class LocalNamesTests(ModsApiTests):
    def test_local_listing_needs_no_network(self):
        p = self.select_new()
        d = self.g / "packs" / p["folder"] / "mods"
        (d / "sodium-fabric-0.6.0.jar").write_bytes(b"x")
        (d / "notes.txt").write_text("ignored")
        self.mr.calls.clear()
        status, body = self.call("GET", "/api/installed", {"kind": "mod", "local": "1"})
        self.assertEqual(status, 200)
        self.assertEqual([(m["file"], m["title"], m["pending"]) for m in body["items"]], [("sodium-fabric-0.6.0.jar", "sodium-fabric-0.6.0.jar", True)])
        self.assertEqual(self.mr.calls, [])


class ToggleAndPinTests(ModsApiTests):
    def test_toggle_disable_enable_and_listing(self):
        p = self.select_new()
        d = self.g / "packs" / p["folder"] / "mods"
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "sodium"})
        status, _ = self.call("POST", "/api/toggle", body={"kind": "mod", "file": "sodium-1.jar"})
        self.assertEqual(status, 200)
        self.assertEqual(sorted(x.name for x in d.iterdir()), ["sodium-1.jar.disabled"])
        items = self.call("GET", "/api/installed", {"kind": "mod"})[1]["items"]
        self.assertEqual([(m["file"], m["title"], m["disabled"]) for m in items], [("sodium-1.jar.disabled", "Sodium", True)])
        local = self.call("GET", "/api/installed", {"kind": "mod", "local": "1"})[1]["items"]
        self.assertEqual([m["file"] for m in local], ["sodium-1.jar.disabled"])
        self.call("POST", "/api/toggle", body={"kind": "mod", "file": "sodium-1.jar.disabled"})
        self.assertEqual(sorted(x.name for x in d.iterdir()), ["sodium-1.jar"])
        self.assertEqual(self.call("POST", "/api/toggle", body={"kind": "mod", "file": "../x.jar"})[0], 400)
        self.call("POST", "/api/toggle", body={"kind": "mod", "file": "sodium-1.jar"})
        self.assertEqual(self.call("POST", "/api/remove", body={"kind": "mod", "file": "sodium-1.jar.disabled"})[0], 200)
        self.assertEqual(list(d.iterdir()), [])

    def test_update_all_skips_disabled_and_pinned(self):
        import details
        p = self.select_new()
        pd = self.g / "packs" / p["folder"]
        self.mr.add("lith", "Lithium", "li-1", "lithium-1.jar", b"L1")
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "sodium"})
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "lith"})
        self.mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"SO2")
        self.mr.add("lith", "Lithium", "li-2", "lithium-2.jar", b"L2")
        details.set_pin(pd, "sodium", "so-1")
        self.call("POST", "/api/toggle", body={"kind": "mod", "file": "lithium-1.jar"})
        items = {m["file"]: m for m in self.call("GET", "/api/installed", {"kind": "mod"})[1]["items"]}
        self.assertTrue(items["sodium-1.jar"]["pinned"])
        self.call("POST", "/api/update-all", body={"kind": "mod"})
        self.assertEqual(sorted(x.name for x in (pd / "mods").iterdir()), ["lithium-1.jar.disabled", "sodium-1.jar"])


class WarningTests(ModsApiTests):
    def test_missing_disabled_and_conflicts(self):
        p = self.select_new()
        d = self.g / "packs" / p["folder"] / "mods"
        self.mr.add("api", "Fabric API", "api-1", "fabric-api-1.jar", b"A1")
        self.mr.add("opt", "OptiFabric", "op-1", "optifabric.jar", b"OP")
        self.mr.add("iris", "Iris", "ir-1", "iris.jar", b"IR")
        self.mr.versions["iris"][0]["dependencies"] = [{"project_id": "sodium", "dependency_type": "required"}]
        self.mr.versions["sodium"][0]["dependencies"] = [{"project_id": "api", "dependency_type": "required"},
                                                       {"project_id": "opt", "dependency_type": "incompatible"}]
        for name, content in [("iris.jar", b"IR"), ("optifabric.jar", b"OP"), ("sodium-1.jar", b"SO1")]:
            (d / name).write_bytes(content)
        w = self.call("GET", "/api/warnings")[1]["warnings"]
        kinds = sorted((x["type"], x["mod"], x["other"]) for x in w)
        self.assertEqual(kinds, [("conflict", "Sodium", "OptiFabric"), ("missing", "Sodium", "Fabric API")])
        missing = next(x for x in w if x["type"] == "missing")
        self.assertEqual(missing["other_id"], "api")
        (d / "sodium-1.jar").rename(d / "sodium-1.jar.disabled")
        w = self.call("GET", "/api/warnings")[1]["warnings"]
        self.assertEqual([(x["type"], x["mod"], x["other"]) for x in w], [("disabled", "Iris", "Sodium")])

    def _jar(self, path, meta=None, nested=None, toml=None):
        """A small mod jar: fabric.mod.json / mods.toml, and jars carried inside it."""
        import io, zipfile
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            if meta is not None:
                z.writestr("fabric.mod.json", json.dumps(meta))
            if toml is not None:
                z.writestr("META-INF/mods.toml", toml)
            for name, data in (nested or {}).items():
                z.writestr(f"META-INF/jars/{name}", data)
        path.write_bytes(buf.getvalue())
        return buf.getvalue()

    def test_no_false_alarms_for_modpack_style_setups(self):
        p = self.select_new()
        d = self.g / "packs" / p["folder"] / "mods"
        self.mr.add("kotlin", "Fabric Language Kotlin", "k1", "flk.jar", b"K")
        self.mr.add("klf", "KotlinLangForge", "klf1", "klf.jar", b"KLF", loaders=("forge", "neoforge"))
        self.mr.add("tpa", "Text Placeholder API", "t1", "tpa.jar", b"TPA")
        self.mr.add("rubidium", "Rubidium", "r1", "rubidium.jar", b"RUB")
        self.mr.add("gone", "Gone", "g1", "gone.jar", b"GONE")
        # Zoomify: one version for Fabric and NeoForge, needing the Kotlin library of each
        zoom = self._jar(d / "zoomify.jar", {"id": "zoomify", "depends": {"fabric-language-kotlin": "*"}})
        self.mr.add("zoom", "Zoomify", "z1", "zoomify.jar", zoom, loaders=("fabric", "neoforge"))
        self.mr.versions["zoom"][0]["dependencies"] = [{"project_id": "kotlin", "dependency_type": "required"},
                                                     {"project_id": "klf", "dependency_type": "required"}]
        (d / "flk.jar").write_bytes(b"K")
        # Mod Menu carries Text Placeholder API inside itself
        mm = self._jar(d / "modmenu.jar", {"id": "modmenu", "depends": {"placeholder-api": "*"}}, nested={"tpa.jar": b"TPA"})
        self.mr.add("modmenu", "Mod Menu", "m1", "modmenu.jar", mm)
        self.mr.versions["modmenu"][0]["dependencies"] = [{"project_id": "tpa", "dependency_type": "required"}]
        # Embeddium stands in for Rubidium (an unknown file, but it says so)
        self._jar(d / "embeddium.jar", {"id": "embeddium", "provides": ["rubidium"]})
        extra = self._jar(d / "extra.jar", {"id": "extra", "depends": {"rubidium": "*"}})
        self.mr.add("extra", "Rubidium Extra", "e1", "extra.jar", extra)
        self.mr.versions["extra"][0]["dependencies"] = [{"project_id": "rubidium", "dependency_type": "required"},
                                                      {"project_id": "nowhere", "dependency_type": "required"}]
        # Modrinth says "gone" is required, but the mod's own file doesn't need it
        torch = self._jar(d / "torch.jar", {"id": "torch", "depends": {"cobweb": "*"}})
        self.mr.add("torch", "Torch hit!", "th1", "torch.jar", torch)
        self.mr.versions["torch"][0]["dependencies"] = [{"project_id": "gone", "dependency_type": "required"}]
        self.assertEqual(self.call("GET", "/api/warnings")[1]["warnings"], [])

    def test_real_missing_mod_is_still_reported(self):
        p = self.select_new()
        d = self.g / "packs" / p["folder"] / "mods"
        self.mr.add("api", "Fabric API", "api-1", "fabric-api-1.jar", b"A1")
        lib = self._jar(d / "lib.jar", toml='[[mods]]\nmodId="libmod"\n[[dependencies.libmod]]\nmodId="api"\nmandatory=true\n'
                                               '[[dependencies.libmod]]\nmodId="forge"\nmandatory=true\n')
        self.mr.add("lib", "Lib Mod", "l1", "lib.jar", lib)
        self.mr.versions["lib"][0]["dependencies"] = [{"project_id": "api", "dependency_type": "required"}]
        w = self.call("GET", "/api/warnings")[1]["warnings"]
        self.assertEqual([(x["type"], x["mod"], x["other"]) for x in w], [("missing", "Lib Mod", "Fabric API")])

    def test_no_mods_no_warnings(self):
        self.select_new()
        self.assertEqual(self.call("GET", "/api/warnings")[1]["warnings"], [])


class QueueSurvivesRestartTests(ModsApiTests):
    """The queue is saved after every change and put back when MC Helper starts again."""

    def _restart(self):
        import mods_api
        with mods_api._qlock:  # what a fresh start looks like: nothing in memory
            mods_api.QUEUE.clear()
            mods_api.FAILED.clear()
            mods_api.PAUSE["reason"] = None
        return mods_api.restore_queue()

    def _line_up(self):
        import mods_api
        p = self.select_new()
        self.mr.add("iris", "Iris", "i1", "iris.jar", b"I")
        mods_api.PAUSE["reason"] = "starting"  # hold the queue so both wait
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "sodium", "title": "Sodium"})
        self.call("POST", "/api/install", body={"kind": "mod", "project_id": "iris", "title": "Iris"})
        return self.g / "packs" / p["folder"] / "mods"

    def test_saved_on_every_change_and_carries_on_after_a_crash(self):
        import json, time, mods_api
        mods_dir = self._line_up()
        saved = json.loads((self.g / "queue.json").read_text())
        self.assertEqual([i["label"] for i in saved["items"]], ["Install Sodium into P", "Install Iris into P"])
        self.assertEqual(saved["items"][0]["spec"]["kind"], "install")
        mods_api.PAUSE["reason"] = None  # it was running when MC Helper "crashed"
        mods_api.save_queue()
        relay.RELAY.last_seen = 0  # Firefox not there yet when MC Helper starts again
        self.assertEqual(self._restart(), 2)
        self.assertEqual(mods_api.PAUSE["reason"], "starting", "waits for Firefox")
        self.assertFalse(mods_dir.exists() and any(mods_dir.iterdir()))
        relay.RELAY.heartbeat()  # Firefox connects: it carries on by itself
        try:
            for _ in range(100):
                if mods_dir.exists() and len(list(mods_dir.iterdir())) == 2 \
                        and not json.loads((self.g / "queue.json").read_text())["items"]:
                    break
                time.sleep(0.05)
        finally:
            relay.RELAY.last_seen = 0
        self.assertEqual(sorted(x.name for x in mods_dir.iterdir()), ["iris.jar", "sodium-1.jar"])
        self.assertEqual(json.loads((self.g / "queue.json").read_text())["items"], [], "done: nothing left saved")

    def test_a_paused_queue_comes_back_paused(self):
        import mods_api
        mods_dir = self._line_up()
        self.call("POST", "/api/queue/stop")
        mods_api.PAUSE["reason"] = "stopped"
        mods_api.save_queue()
        self.assertEqual(self._restart(), 2)
        self.assertEqual(mods_api.PAUSE["reason"], "stopped")
        self.assertFalse(mods_dir.exists() and any(mods_dir.iterdir()), "nothing runs until Resume")
        self.call("POST", "/api/queue/resume")
        self.assertEqual(sorted(x.name for x in mods_dir.iterdir()), ["iris.jar", "sodium-1.jar"])

    def test_a_job_that_cant_come_back_is_skipped(self):
        import json, mods_api
        (self.g / "queue.json").write_text(json.dumps({"paused": "stopped", "items": [
            {"label": "Old thing", "spec": {"kind": "no-such-kind", "args": {}}},
            {"label": "Import", "spec": {"kind": "import_file", "args": {"path": str(self.g / "gone.mrpack")}}}]}))
        self.assertEqual(self._restart(), 0)
        self.assertEqual(mods_api.QUEUE, [])

    def test_failed_jobs_can_be_retried_even_after_a_restart(self):
        import mods_api
        p = self.select_new()
        status, body = self.call("POST", "/api/install", body={"kind": "mod", "project_id": "later", "title": "Later"})
        t = self.tasks.snapshot()
        self.assertIn("No version", t["error"])
        q = self.call("GET", "/api/queue")[1]
        self.assertEqual([(f["label"], f["can_retry"]) for f in q["failed"]], [("Install Later into P", True)])
        self.assertEqual(t["retry_id"], q["failed"][0]["id"], "the error message can offer Retry")
        self.assertEqual(self._restart(), 0)  # nothing waiting, but the failure is remembered
        q = self.call("GET", "/api/queue")[1]
        self.assertEqual(len(q["failed"]), 1)
        self.mr.add("later", "Later", "l1", "later.jar", b"L")  # now it exists
        status, body = self.call("POST", "/api/queue/retry", body={"id": q["failed"][0]["id"]})
        self.assertEqual(status, 200)
        self.assertTrue((self.g / "packs" / p["folder"] / "mods" / "later.jar").is_file())
        self.assertEqual(self.call("GET", "/api/queue")[1]["failed"], [])
        self.assertEqual(self.call("POST", "/api/queue/retry", body={"id": "nope"})[0], 400)

