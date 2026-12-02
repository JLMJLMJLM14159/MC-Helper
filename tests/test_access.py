import datetime
import http.client
import json
import os
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import relay
import access
import config
import ed25519
import server

SECRET = bytes(range(32))
PUB = ed25519.public_key(SECRET)
UUID = "069a79f444e94726a5befca90e38aaf5"
OTHER = "853c80ef3c3749fdaa49938b674adae6"


class KeyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())  # no owner secret here
        access.check_key.cache_clear()

    def st(self, account, key, pub=PUB, today="2026-12-01"):
        return access.status(account, key, pub, self.tmp, today)

    def test_no_public_key_means_unlocked(self):
        self.assertEqual(self.st(None, None, pub=None), {"enabled": False, "unlocked": True})

    def test_needs_sign_in_then_key(self):
        self.assertFalse(self.st(None, None)["unlocked"])
        s = self.st({"username": "Notch", "uuid": UUID}, None)
        self.assertFalse(s["unlocked"])
        self.assertEqual(s["request"], f"Notch {UUID}")

    def test_good_key_unlocks_only_its_account(self):
        key = access.make_key(SECRET, "069a79f4-44e9-4726-a5be-fca90e38aaf5", "Notch")
        self.assertTrue(self.st({"uuid": UUID}, key)["unlocked"])
        self.assertTrue(self.st({"uuid": UUID}, "  " + key[:20] + "\n" + key[20:])["unlocked"])
        s = self.st({"uuid": OTHER}, key)
        self.assertFalse(s["unlocked"])
        self.assertIn("Notch", s["reason"])

    def test_key_from_another_secret_fails(self):
        key = access.make_key(bytes(32), UUID)
        self.assertIn("wasn't made for this copy", self.st({"uuid": UUID}, key)["reason"])

    def test_tampered_key_fails(self):
        key = access.make_key(SECRET, UUID)
        head, body, sig = key.split(".")
        forged = access.make_key(bytes(32), OTHER).split(".")[1]
        self.assertFalse(self.st({"uuid": OTHER}, f"{head}.{forged}.{sig}")["unlocked"])
        self.assertFalse(self.st({"uuid": UUID}, "nonsense")["unlocked"])
        self.assertFalse(self.st({"uuid": UUID}, "MCH1.@@@.@@@")["unlocked"])

    def test_expiry(self):
        key = access.make_key(SECRET, UUID, expires=datetime.date(2026, 12, 1))
        self.assertTrue(self.st({"uuid": UUID}, key, today="2026-12-01")["unlocked"])
        self.assertIn("ran out", self.st({"uuid": UUID}, key, today="2026-12-02")["reason"])

    def test_owner_pc_is_unlocked(self):
        (self.tmp / access.SECRET_NAME).write_text(SECRET.hex())
        self.assertTrue(self.st(None, None)["owner"])


class OwnerToolTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "helper"
        (self.root / "app").mkdir(parents=True)
        (self.root / "app" / "x.py").write_text("x")
        (self.root / "app" / "owner_tools.py").write_text("x")
        (self.root / "start.bat").write_text("x")
        (self.root / "game").mkdir()
        (self.root / "game" / "world.dat").write_text("x")
        self.patches = [mock.patch.dict(os.environ, {"MC_HELPER_OWNER_DIR": str(self.tmp / "owner")}),
                        mock.patch.object(access, "PUB_FILE", self.root / "app" / "owner.pub"),
                        mock.patch.object(config, "ROOT", self.root)]
        for p in self.patches:
            p.start()
        import owner_tools
        self.ot = owner_tools

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_setup_key_share(self):
        self.ot.setup()
        pub = access.load_pub()
        self.assertTrue(access.is_owner(pub))
        self.assertIn("Already", self.ot.setup())
        key = self.ot.make(f"Notch {UUID}", days=3)
        self.assertIsNone(access.check_key(key, pub, UUID, datetime.date.today().isoformat()))
        self.assertIn(UUID, (self.tmp / "owner" / "issued-keys.txt").read_text())
        names = zipfile.ZipFile(self.ot.share()).namelist()
        self.assertIn("mc-helper/app/owner.pub", names)
        self.assertIn("mc-helper/start.bat", names)
        self.assertNotIn("mc-helper/app/owner_tools.py", names)
        self.assertFalse([n for n in names if "game" in n])

    def test_list_issued_keys(self):
        self.ot.setup()
        self.assertIn("haven't made", self.ot.list_text())
        self.ot.make(f"Notch {UUID}", days=3)
        self.ot.make(f"Jeb Smith {OTHER}")
        keys = self.ot.issued()
        self.assertEqual([(k["name"], k["uuid"], k["expired"]) for k in keys], [("Notch", UUID, False), ("Jeb Smith", OTHER, False)])
        self.assertEqual(keys[1]["expires"], "never")
        self.assertIn("Jeb Smith", self.ot.list_text())

    def test_setup_refuses_someone_elses_copy(self):
        access.PUB_FILE.write_text(PUB.hex())
        with self.assertRaises(SystemExit):
            self.ot.setup()
        with self.assertRaises(SystemExit):
            self.ot.make(UUID)
        self.ot.setup(replace=True)
        self.assertNotEqual(access.load_pub(), PUB)

    def _signed_in(self, email, username):
        from portablemc.auth import AuthDatabase, MicrosoftAuthSession
        game = self.root / "game"
        game.mkdir(exist_ok=True)
        sess = MicrosoftAuthSession()
        sess.username, sess.uuid = username, UUID
        db = AuthDatabase(game / "portablemc_auth.json")
        db.put(email, sess)
        db.save()
        config.save_config({"email": email}, self.root / "config.json")

    def test_only_the_owners_account_can_use_the_tools(self):
        import hashlib
        test_owner = hashlib.sha256(b"owner@example.com").hexdigest()  # (the real email stays out of the code)
        with mock.patch.object(config, "CONFIG_FILE", self.root / "config.json"), \
                mock.patch.object(config, "GAME_DIR", self.root / "game"), \
                mock.patch.object(self.ot, "OWNER_EMAIL_SHA256", test_owner):
            self.assertIn("sign in", self.ot.owner_problem())
            with self.assertRaises(SystemExit):
                self.ot.main(["list"])
            self._signed_in("friend@example.com", "Friend")
            self.assertIn("signed in as Friend", self.ot.owner_problem())
            self._signed_in("someone@example.com", "JLMJLMJLM7585")  # right name, wrong email
            self.assertIsNotNone(self.ot.owner_problem())
            self._signed_in("Owner@Example.com", "JLMJLMJLM7585")
            self.assertIsNone(self.ot.owner_problem(), "the owner (email in any letter case)")
            self.ot.main(["list"])  # runs

    def test_parse_request(self):
        self.assertEqual(self.ot.parse_request(f"Notch {UUID}"), (UUID, "Notch"))
        self.assertEqual(self.ot.parse_request("Notch"), (None, "Notch"))


class GateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.srv = server.make_server(port=0, relay_obj=relay.Relay())
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        server.API[("GET", "/api/test-thing")] = lambda q, b: (200, {"ok": True})

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        server.API.pop(("GET", "/api/test-thing"), None)

    def req(self, path):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request("GET", path, headers={"Host": f"127.0.0.1:{self.port}", "X-MC-Helper": "1"})
        res = conn.getresponse()
        return res.status, json.loads(res.read() or b"{}")

    def test_locked_blocks_actions_but_not_log(self):
        reason = ["Locked!"]
        gate = lambda: reason[0]
        server.ACCESS_GATE.append(gate)
        try:
            self.assertEqual(self.req("/api/test-thing"), (403, {"error": "Locked!", "locked": True}))
            self.assertEqual(self.req("/api/log")[0], 200)
            reason[0] = None
            self.assertEqual(self.req("/api/test-thing"), (200, {"ok": True}))
        finally:
            server.ACCESS_GATE.remove(gate)


class ApiTests(unittest.TestCase):
    def setUp(self):
        import access_api
        self.api = access_api
        self.tmp = Path(tempfile.mkdtemp())
        access.check_key.cache_clear()
        self.patches = [mock.patch.object(access_api, "CONFIG_PATH", self.tmp / "config.json"),
                        mock.patch.object(access, "load_pub", lambda path=None: PUB),
                        mock.patch.dict(os.environ, {"MC_HELPER_OWNER_DIR": str(self.tmp)}),
                        mock.patch.object(access_api, "_account", lambda: {"username": "Notch", "uuid": UUID})]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def test_enter_key(self):
        self.assertEqual(self.api._gate(), "This copy of MC Helper needs an access key.")
        status, body = self.api.post_key({}, {"key": access.make_key(bytes(32), UUID)})
        self.assertEqual(status, 400)
        self.assertNotIn("access_key", config.load_config(self.tmp / "config.json"))
        status, _ = self.api.post_key({}, {"key": access.make_key(SECRET, UUID)})
        self.assertEqual(status, 200)
        self.assertIsNone(self.api._gate())


if __name__ == "__main__":
    unittest.main()
