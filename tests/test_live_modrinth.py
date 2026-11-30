"""Real Modrinth through the relay (a Python stand-in plays the extension). LIVE=1 only."""
import base64
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

from helpers import FakeWorker, relay  # noqa: F401
import mods
import mrpack
import packs


class NetWorker(FakeWorker):
    def _run(self):
        def do(job):
            body = base64.b64decode(job["body_b64"]) if job["body_b64"] else None
            req = urllib.request.Request(job["url"], body, job["headers"], method=job["method"])
            try:
                with urllib.request.urlopen(req, timeout=300) as r:
                    self.relay.complete(job["id"], r.status, dict(r.headers), r.read())
            except urllib.error.HTTPError as e:
                self.relay.complete(job["id"], e.code, dict(e.headers), e.read())
            except Exception as e:
                self.relay.fail(job["id"], str(e))
        while not self._stop.is_set():
            self.relay.heartbeat()
            job = self.relay.next_job(0.2)
            if job:
                threading.Thread(target=do, args=(job,), daemon=True).start()


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live Modrinth")
class LiveModrinth(unittest.TestCase):
    def setUp(self):
        mods.SUBMIT = None
        self.g = Path(tempfile.mkdtemp())

    def test_browse_popular_page_2(self):
        with NetWorker({}):
            r = mods.browse("", kind="mod", mc_version="1.21.1", loader="fabric", page=2)
            rp = mods.browse("", kind="resourcepack", mc_version="1.21.1", loader="fabric")
        print("\n  popular page 2:", [h["title"] for h in r["hits"][:5]], "pages", r["pages"])
        self.assertEqual((r["page"], len(r["hits"])), (2, 20))
        self.assertGreater(r["pages"], 100)
        self.assertEqual(len(rp["hits"]), 20)

    def test_datapack_as_mod_and_via_paxi_and_shader_support(self):
        pack = packs.create_pack(self.g, "Neo", "1.21.1", "neoforge", "21.1.268")
        d = packs.pack_dir(self.g, pack["folder"])
        P = dict(mc_version="1.21.1", loader="neoforge")
        with NetWorker({}):
            r = mods.install_content(d, "terralith", kind="datapack", **P)
            self.assertEqual(r["where"], "mods")
            # find a data pack that only ships as a plain data pack for 1.21.1
            only_dp = None
            for page in (1, 2, 3):
                for h in mods.browse("", kind="datapack", page=page, **P)["hits"]:
                    if not mods._versions(h["project_id"], ["neoforge"], "1.21.1") and mods._versions(h["project_id"], ["datapack"], "1.21.1"):
                        only_dp = h
                        break
                if only_dp:
                    break
            self.assertIsNotNone(only_dp, "no plain data pack found")
            r2 = mods.install_content(d, only_dp["project_id"], kind="datapack", **P)
            support = mods.shader_support(d, **P)
        print("\n  terralith →", r["added"], "|", only_dp["title"], "→", r2)
        self.assertEqual(r2["where"], "paxi")
        self.assertTrue(any("paxi" in n.lower() for n in os.listdir(d / "mods")))
        self.assertEqual(support, {"installed": False, "mod": "iris"})

    def test_install_real_modpack(self):
        with NetWorker({}):
            hits = mods.browse("", kind="modpack", mc_version="", loader="", page=1)["hits"]
            # smallest well-known pack: Fabulously Optimized
            pack = mrpack.install_modpack(self.g, "fabulously-optimized")
        d = packs.pack_dir(self.g, pack["folder"])
        jars = list((d / "mods").glob("*.jar"))
        print("\n  modpacks page 1:", [h["title"] for h in hits[:3]], "| installed", pack["name"],
              pack["mc_version"], pack["loader"], pack["loader_version"], len(jars), "mods")
        self.assertEqual(pack["loader"], "fabric")
        self.assertGreater(len(jars), 10)
        self.assertTrue((d / "config").is_dir() or (d / "options.txt").exists())


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live Modrinth")
class LiveVanilla(unittest.TestCase):
    def test_vanilla_datapack_and_shader(self):
        mods.SUBMIT = None
        g = Path(tempfile.mkdtemp())
        pack = packs.create_pack(g, "Plain", "1.21.1", "vanilla", "1.21.1")
        d = packs.pack_dir(g, pack["folder"])
        V = dict(mc_version="1.21.1", loader="vanilla")
        with NetWorker({}):
            dp = mods.browse("", kind="datapack", **V)["hits"]
            r = mods.install_content(d, "terralith", kind="datapack", **V)
            sh = mods.browse("", kind="shader", **V)["hits"]
            mods.install_content(d, sh[0]["project_id"], kind="shader", **V)
        print("\n  worldgen-tagged on page 1:", sum(h["worldgen"] for h in dp), "| terralith →", r, "| shader:", sh[0]["title"])
        self.assertEqual(r["where"], "new-world")
        self.assertTrue(any(p.suffix == ".zip" for p in (d / "new-world-datapacks").iterdir()))
        self.assertTrue(any((d / "resourcepacks").iterdir()))


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live Modrinth")
class LiveDetails(unittest.TestCase):
    def test_details_versions_install_version_export_import(self):
        import details
        mods.SUBMIT = None
        g = Path(tempfile.mkdtemp())
        pack = packs.create_pack(g, "Live", "1.21.1", "fabric", "0.16.9")
        d = packs.pack_dir(g, pack["folder"])
        with NetWorker({}):
            p = details.project("sodium")
            vs = details.versions("sodium", loader="fabric", mc="1.21.1", channel="release")
            deps = details.dependencies("iris", loader="fabric", mc="1.21.1")
            inc = details.included("fabulously-optimized")
            older = vs["items"][-1]
            r = details.install_version(d, older["id"], kind="mod", mc_version="1.21.1", loader="fabric")
            newest = vs["items"][0]
            r2 = details.install_version(d, newest["id"], kind="mod", mc_version="1.21.1", loader="fabric")
            warns = mods.warnings(d / "mods")
            data = mrpack.export_pack(g, pack["folder"])
            again = mrpack.install_mrpack_bytes(g, data)
        print(f"\n  {p['title']} by {[m['username'] for m in p['members']][:2]} | {vs['total']} fabric 1.21.1 releases |"
              f" iris needs {[x['title'] for x in deps if x['type']=='required']} | FO includes {len(inc)} mods |"
              f" old→{r['added']} new→{r2['added']} | warnings {warns} | re-imported {again['name']}")
        self.assertTrue(p["body"])
        self.assertGreater(vs["total"], 1)
        self.assertTrue(all("fabric" in v["loaders"] and "1.21.1" in v["game_versions"] for v in vs["items"]))
        self.assertTrue(any(x["title"] == "Sodium" for x in deps))
        self.assertGreater(len(inc), 10)
        self.assertEqual(sorted(x.name for x in (d / "mods").iterdir()), sorted(set(r2["added"])))
        self.assertEqual(sorted(x.name for x in (packs.pack_dir(g, again["folder"]) / "mods").iterdir()),
                         sorted(x.name for x in (d / "mods").iterdir()))


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live Modrinth")
class LiveModpackLink(unittest.TestCase):
    def test_install_lock_add_and_change_version(self):
        import details, modpack_link
        mods.SUBMIT = None
        g = Path(tempfile.mkdtemp())
        with NetWorker({}):
            pack = mrpack.install_modpack(g, "fabulously-optimized")
            d = packs.pack_dir(g, pack["folder"])
            locked_before = len(modpack_link.info(d)["files"])
            added = mods.install(d / "mods", "journeymap", mc_version=pack["mc_version"], loader="fabric")
            mine = added[0]
            some_locked = sorted(modpack_link.info(d)["files"])[0].split("/", 1)[1]
            if some_locked.endswith(".jar"):
                mods.toggle(d / "mods", some_locked)
            versions = [v for v in details.versions("fabulously-optimized")["items"]
                        if v["id"] != modpack_link.info(d)["version_id"] and "fabric" in v["loaders"]]
            target = versions[0]
            modpack_link.update(g, pack["folder"], target["id"])
        link = modpack_link.info(d)
        print(f"\n  {pack['name']} {pack['mc_version']}: {locked_before} locked files; added {mine}; "
              f"switched to {target['version_number']} ({link['files'].__len__()} locked files), MC {packs.get_pack(g, pack['folder'])['mc_version']}")
        self.assertEqual(link["version_id"], target["id"])
        self.assertTrue((d / "mods" / mine).is_file(), "your added mod is kept")
        self.assertFalse(modpack_link.is_locked(d, "mod", "fabric", mine))
        for rel in link["files"]:
            self.assertTrue((d / rel).is_file() or Path(str(d / rel) + ".disabled").is_file(), rel)


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live")
class LiveElsewhere(unittest.TestCase):
    def test_real_play_list_and_real_curl(self):
        import subprocess, store, elsewhere, relay as relay_mod, loaders
        g = Path(tempfile.mkdtemp())
        store.configure(g / "cache")
        pack = {"mc_version": "1.21.1", "loader": "vanilla", "loader_version": "1.21.1"}
        with NetWorker({}):
            v = loaders.make_version(pack, g / "game", g / "game" / "packs" / "t")
            v.set_auth_offline("T", None)
            with relay_mod.collecting() as entries:
                try:
                    v.install()
                except relay_mod.Collected:
                    pass
        plan = elsewhere.save_plan(g / "plan", "Play test", entries[:25])
        print(f"\n  full list for vanilla 1.21.1: {len(entries)} files, {sum(int(e['size'] or 0) for e in entries)/1048576:.0f} MB; curl test on 25")
        self.assertGreater(len(entries), 3000)
        out = subprocess.run(["curl", "--parallel", "--parallel-max", "8", "--create-dirs", "--fail", "--retry", "3", "-s", "-K", "mc-download.txt"],
                             cwd=g / "plan", capture_output=True, text=True, timeout=300)
        self.assertEqual(out.returncode, 0, out.stderr[-500:])
        (g / "inbox").mkdir()
        os.replace(g / "plan" / "files", g / "inbox" / "files")
        r = store.import_inbox(g / "inbox")
        st = elsewhere.status(g / "plan")
        print(f"  curl fetched {r['added']} files; ready {st['ready']} of {st['count']}")
        self.assertEqual((st["ready"], st["count"]), (25, 25))
