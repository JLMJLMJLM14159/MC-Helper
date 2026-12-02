"""Runs the real extension/background.js under Node as the relay worker."""
import json
import os
import subprocess
import threading
import unittest
from pathlib import Path

from helpers import relay
import server

BG = Path(__file__).resolve().parent.parent / "extension" / "background.js"
MANIFEST = BG.parent / "manifest.json"


class ExtensionTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        server.LONG_POLL_SECONDS = 1.0
        cls.relay = relay.Relay()
        cls.srv = server.make_server(port=7878, relay_obj=cls.relay)
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        env = dict(os.environ, NODE_USE_ENV_PROXY="1", NODE_NO_WARNINGS="1")
        cls.progress_calls = []
        orig = cls.relay.progress
        cls.relay.progress = lambda job_id, received: (cls.progress_calls.append(received), orig(job_id, received))
        # Report progress on every chunk in tests (the extension's default is every 500 ms).
        cls.node = subprocess.Popen(["node", "-e", f"globalThis.MC_HELPER_PROGRESS_MS = 0; require({str(BG)!r})"], env=env)
        import time
        for _ in range(100):
            if cls.relay.connected():
                break
            time.sleep(0.1)

    @classmethod
    def tearDownClass(cls):
        cls.node.kill()
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_real_fetch_through_worker(self):
        status, headers, body = self.relay.submit("GET", "https://meta.fabricmc.net/v2/versions/loader/1.21.1", {}, None, timeout=60)
        self.assertEqual(status, 200)
        self.assertIsInstance(json.loads(body), list)

    def test_binary_body_intact(self):
        # Fabric loader jar: binary, starts with the zip magic. Streamed with live progress.
        url = "https://maven.fabricmc.net/net/fabricmc/fabric-loader/0.16.9/fabric-loader-0.16.9.jar"
        m = relay.Meter()
        status, _, body = self.relay.submit("GET", url, {}, None, timeout=120, meter=m)
        self.assertGreater(len(self.progress_calls), 1, "extension should report bytes while downloading")
        self.assertEqual(m.snapshot()["done"], len(body))
        self.assertEqual(status, 200)
        self.assertEqual(body[:2], b"PK")
        self.assertGreater(len(body), 100_000)

    def test_post_with_body_and_headers(self):
        # A POST with a body and custom headers must come back as the server's real 4xx answer.
        # (Xbox is blocked from the test machine; Fabric's meta rejects POST with 4xx.)
        status, _, _ = self.relay.submit(
            "POST", "https://meta.fabricmc.net/v2/versions/loader",
            {"Content-Type": "application/json", "x-xbl-contract-version": "1"}, b'{"Properties":{}}', timeout=60)
        self.assertGreaterEqual(status, 400)
        self.assertLess(status, 500)

    def test_disallowed_host_fails(self):
        with self.assertRaises(relay.RelayError) as cm:
            self.relay.submit("GET", "https://example.com/", {}, None, timeout=30)
        self.assertIn("host not allowed", str(cm.exception))

    def test_manifest_hosts_match_allowed_hosts(self):
        manifest = json.loads(MANIFEST.read_text())
        self.assertEqual(manifest["browser_specific_settings"]["gecko"]["data_collection_permissions"], {"required": ["none"]})
        # Must match the listing already on addons.mozilla.org.
        self.assertEqual(manifest["browser_specific_settings"]["gecko"]["id"], "mc-relay-test@localhost")
        perms = manifest["permissions"]
        self.assertIn("http://127.0.0.1/*", perms)
        for p in perms:
            self.assertNotRegex(p, r"://[^/]+:\d+/", "Firefox ignores match patterns with ports")
        src = BG.read_text()
        self.assertEqual(manifest["version"], "0.10.0")
        for host in ["login.live.com", "piston-data.mojang.com", "resources.download.minecraft.net",
                     "maven.fabricmc.net", "cdn.modrinth.com", "maven.neoforged.net",
                     "maven.minecraftforge.net", "files.minecraftforge.net", "repo1.maven.org",
                     "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com",
                     "raw.githubusercontent.com", "gitlab.com", "sessionserver.mojang.com", "textures.minecraft.net",
                     "www.curseforge.com", "mediafilez.forgecdn.net", "edge.forgecdn.net", "api.cfwidget.com", "api.github.com", "codeload.github.com"]:
            self.assertIn(f"https://{host}/*", perms)
            self.assertIn(f"'{host}'", src)


if __name__ == "__main__":
    unittest.main()
