import http.client
import json
import io
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import relay
import config
import server
import updater


def helper_zip(extra=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("mc-helper/app/server.py", "NEW SERVER")
        z.writestr("mc-helper/app/web/index.html", "NEW PAGE")
        z.writestr("mc-helper/app/owner.pub", "SOMEONE ELSES LOCK")
        z.writestr("mc-helper/start.bat", "NEW BAT")
        z.writestr("mc-helper/owner-tools.bat", "OWNER BAT")
        z.writestr("mc-helper/app/owner_tools.py", "OWNER PY")
        z.writestr("mc-helper/extension/manifest.json", "{}")
        z.writestr("mc-helper/python/PUT_PYTHON_HERE.txt", "x")
        z.writestr("mc-helper/config.json", '{"pack": "evil"}')
        for k, v in (extra or {}).items():
            z.writestr(k, v)
    return buf.getvalue()


class UpdaterTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        (self.root / "app").mkdir()
        (self.root / "app" / "server.py").write_text("OLD")
        (self.root / "app" / "owner.pub").write_text("MY LOCK")
        (self.root / "config.json").write_text('{"pack": "mine"}')
        (self.root / "game" / "packs").mkdir(parents=True)
        (self.root / "python").mkdir()
        (self.root / "python" / "python.exe").write_text("exe")

    def test_owner_tools_only_on_the_owners_pc(self):
        z = self.root.parent / f"{self.root.name}-o.zip"
        z.write_bytes(helper_zip())
        (self.root / "owner-tools.bat").write_text("old")
        updater.apply(z, self.root, owner=False)
        self.assertFalse((self.root / "owner-tools.bat").exists(), "removed on someone else's copy")
        self.assertFalse((self.root / "app" / "owner_tools.py").exists())
        self.assertEqual((self.root / "app" / "server.py").read_text(), "NEW SERVER")
        updater.apply(z, self.root, owner=True)
        self.assertEqual((self.root / "owner-tools.bat").read_text(), "OWNER BAT")
        self.assertEqual((self.root / "app" / "owner_tools.py").read_text(), "OWNER PY")

    def test_replaces_only_helper_files(self):
        z = self.root.parent / f"{self.root.name}.zip"
        z.write_bytes(helper_zip())
        self.assertEqual(updater.apply(z, self.root, owner=True), 6)
        self.assertEqual((self.root / "app" / "server.py").read_text(), "NEW SERVER")
        self.assertEqual((self.root / "app" / "web" / "index.html").read_text(), "NEW PAGE")
        self.assertEqual((self.root / "app" / "owner.pub").read_text(), "MY LOCK")
        self.assertEqual((self.root / "config.json").read_text(), '{"pack": "mine"}')
        self.assertFalse((self.root / "python" / "PUT_PYTHON_HERE.txt").exists())
        self.assertEqual([p.name for p in self.root.iterdir() if p.name.startswith(".update")], [])

    def test_refuses_other_zips(self):
        z = self.root.parent / f"{self.root.name}-bad.zip"
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zz:
            zz.writestr("something/else.txt", "x")
        z.write_bytes(buf.getvalue())
        with self.assertRaisesRegex(ValueError, "MC Helper zip"):
            updater.apply(z, self.root)
        for bad in ("mc-helper/app/../../evil.txt", "mc-helper/app/..\\..\\evil.txt"):
            z.write_bytes(helper_zip({bad: "x"}))
            with self.assertRaisesRegex(ValueError, "unsafe"):
                updater.apply(z, self.root)
        self.assertEqual((self.root / "app" / "server.py").read_text(), "OLD")


class SelfUpdateRouteTests(unittest.TestCase):
    def test_upload_applies_and_asks_to_restart(self):
        root = Path(tempfile.mkdtemp())
        (root / "app").mkdir()
        srv = server.make_server(port=0, relay_obj=relay.Relay())
        port = srv.server_address[1]
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        restarted = []
        try:
            with mock.patch.object(config, "ROOT", root), mock.patch.object(server, "RESTART_HOOK", [lambda: restarted.append(1)]):
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                conn.request("POST", "/api/self-update", body=helper_zip(),
                             headers={"Host": f"127.0.0.1:{port}", "X-MC-Helper": "1"})
                res = conn.getresponse()
                self.assertEqual(res.status, 200)
                self.assertTrue(json.loads(res.read())["restarting"])
            self.assertEqual(restarted, [1])
            self.assertEqual((root / "app" / "server.py").read_text(), "NEW SERVER")
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()
