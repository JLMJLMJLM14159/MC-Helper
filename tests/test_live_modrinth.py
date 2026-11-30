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
