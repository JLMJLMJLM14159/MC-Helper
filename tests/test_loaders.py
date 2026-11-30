import json
import os
import tempfile
import unittest
from pathlib import Path

from helpers import FakeWorker, relay  # noqa: F401
import loaders

FABRIC = "https://meta.fabricmc.net/v2/versions/loader/"
NEO = "https://maven.neoforged.net/api/maven/latest/version/releases/net%2Fneoforged%2F"
PROMOS = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"
MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"


def j(o):
    return (200, json.dumps(o).encode())


class LoaderTests(unittest.TestCase):

    def test_list_releases(self):
        with FakeWorker({MANIFEST: j({"versions": [
                {"id": "26.3", "type": "release"}, {"id": "26.4-snapshot-1", "type": "snapshot"},
                {"id": "1.21.1", "type": "release"}]})}):
            self.assertEqual(loaders.list_releases(), ["26.3", "1.21.1"])

    def test_fabric_prefers_stable(self):
        with FakeWorker({FABRIC + "1.21.1": j([{"loader": {"version": "0.17.0-beta", "stable": False}},
                                              {"loader": {"version": "0.16.9", "stable": True}}])}):
            self.assertEqual(loaders.resolve_loader_version("fabric", "1.21.1"), "0.16.9")

    def test_fabric_unknown_version(self):
        with FakeWorker({FABRIC + "1.99": (400, b"no")}):
            self.assertIsNone(loaders.resolve_loader_version("fabric", "1.99"))
        with FakeWorker({FABRIC + "1.98": j([])}):
            self.assertIsNone(loaders.resolve_loader_version("fabric", "1.98"))

    def test_floors_make_no_request(self):
        with FakeWorker({}) as w:
            self.assertIsNone(loaders.resolve_loader_version("fabric", "1.13.2"))
            self.assertIsNone(loaders.resolve_loader_version("neoforge", "1.19.4"))
            self.assertIsNone(loaders.resolve_loader_version("forge", "1.7.10"))
        self.assertEqual(w.seen, [])

    def test_neoforge_prefixes(self):
        cases = {
            "1.21.1": ("neoforge", "21.1.", "21.1.268"),
            "1.21": ("neoforge", "21.0.", "21.0.167"),
            "26.1": ("neoforge", "26.1.0.", "26.1.0.19"),
            "26.1.2": ("neoforge", "26.1.2.", "26.1.2.130"),
            "1.20.1": ("forge", "1.20.1-", "1.20.1-47.1.106"),
        }
        for mc, (artifact, prefix, ver) in cases.items():
            url = f"{NEO}{artifact}?filter={prefix}"
            with FakeWorker({url: j({"isSnapshot": False, "version": ver})}):
                self.assertEqual(loaders.resolve_loader_version("neoforge", mc), ver, mc)

    def test_neoforge_wrong_prefix_rejected(self):
        with FakeWorker({NEO + "neoforge?filter=26.1.0.": j({"version": "26.1.2.130"})}):
            self.assertIsNone(loaders.resolve_loader_version("neoforge", "26.1"))
        with FakeWorker({NEO + "neoforge?filter=21.5.": (404, b"")}):
            self.assertIsNone(loaders.resolve_loader_version("neoforge", "1.21.5"))

    def test_forge_recommended_then_latest(self):
        promos = j({"promos": {"1.20.1-recommended": "47.3.0", "1.20.1-latest": "47.4.1", "1.21.4-latest": "54.0.1"}})
        with FakeWorker({PROMOS: promos}):
            self.assertEqual(loaders.resolve_loader_version("forge", "1.20.1"), "47.3.0")
            self.assertEqual(loaders.resolve_loader_version("forge", "1.21.4"), "54.0.1")
            self.assertIsNone(loaders.resolve_loader_version("forge", "1.21.5"))

    def test_unknown_loader(self):
        with self.assertRaises(ValueError):
            loaders.resolve_loader_version("quilt", "1.21.1")

    def test_make_version_types(self):
        from portablemc.fabric import FabricVersion
        from portablemc.forge import ForgeVersion, _NeoForgeVersion
        d = Path(tempfile.mkdtemp())
        f = loaders.make_version({"mc_version": "1.21.1", "loader": "fabric", "loader_version": "0.16.9"}, d, d / "p")
        self.assertIsInstance(f, FabricVersion)
        self.assertEqual((f.vanilla_version, f.loader_version), ("1.21.1", "0.16.9"))
        self.assertEqual(f.context.work_dir, d / "p")
        n = loaders.make_version({"mc_version": "1.21.1", "loader": "neoforge", "loader_version": "21.1.268"}, d, d / "p")
        self.assertIsInstance(n, _NeoForgeVersion)
        self.assertEqual(n.forge_version, "21.1.268")
        g = loaders.make_version({"mc_version": "1.20.1", "loader": "forge", "loader_version": "47.3.0"}, d, d / "p")
        self.assertEqual(type(g), ForgeVersion)
        self.assertEqual(g.forge_version, "1.20.1-47.3.0")


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live installs")
class LiveLoaderTests(unittest.TestCase):
    def install(self, mc, loader):
        from test_game import LiveInstallTests  # noqa: F401  (NetWorker lives in that test)
        import base64, threading, urllib.request, urllib.error
        from helpers import FakeWorker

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

        d = Path(os.environ.get("LIVE_DIR") or tempfile.mkdtemp())
        with NetWorker({}):
            lv = loaders.resolve_loader_version(loader, mc)
            self.assertIsNotNone(lv)
            v = loaders.make_version({"mc_version": mc, "loader": loader, "loader_version": lv}, d, d / "packs" / "t")
            v.set_auth_offline("Test", None)  # install only; never launched
            return v.install()

    def test_neoforge_1_21_1(self):
        env = self.install("1.21.1", "neoforge")
        self.assertIn(env.main_class, ("cpw.mods.bootstraplauncher.BootstrapLauncher", "net.neoforged.fml.startup.Client"))
        self.assertTrue(any("21.1." in a for a in env.jvm_args + env.game_args), "must be NeoForge 21.1.x, not 21.10.x")

    def test_vanilla_1_12_2(self):
        env = self.install("1.12.2", "vanilla")
        self.assertEqual(env.main_class, "net.minecraft.client.main.Main")

    def test_fabric_26_3(self):
        env = self.install("26.3", "fabric")
        self.assertIn("fabricmc", env.main_class)


if __name__ == "__main__":
    unittest.main()


class VanillaLoaderTests(unittest.TestCase):
    def test_vanilla_any_release_without_requests(self):
        with FakeWorker({}) as w:
            self.assertEqual(loaders.resolve_loader_version("vanilla", "1.8.9"), "1.8.9")
            self.assertEqual(loaders.resolve_loader_version("vanilla", "26.3"), "26.3")
        self.assertEqual(w.seen, [])
        self.assertEqual(loaders.LOADER_NAMES["vanilla"], "Vanilla")

    def test_make_vanilla_version(self):
        from portablemc.standard import Version
        from portablemc.fabric import FabricVersion
        d = Path(tempfile.mkdtemp())
        v = loaders.make_version({"mc_version": "1.21.1", "loader": "vanilla", "loader_version": "1.21.1"}, d, d / "p")
        self.assertIs(type(v), Version)
        self.assertEqual(v.version, "1.21.1")
        self.assertEqual(v.context.work_dir, d / "p")
