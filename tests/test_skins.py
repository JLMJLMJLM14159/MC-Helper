import base64
import json
import struct
import unittest
import zlib

from helpers import FakeWorker, relay  # noqa: F401
from test_game import GameTestBase, PlayTests, MicrosoftAuthSession
import game
import skins

PROFILE = "https://api.minecraftservices.com/minecraft/profile"


def png(w, h):
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)) + chunk(b"IEND", b"")


class SkinTests(GameTestBase):
    def setUp(self):
        super().setUp()
        PlayTests._store_session(self, {})
        self._v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda s: True

    def tearDown(self):
        MicrosoftAuthSession.validate = self._v

    def test_current_skin(self):
        body = json.dumps({"name": "Steve", "skins": [{"url": "http://textures.minecraft.net/texture/abc", "variant": "SLIM", "state": "ACTIVE"}],
                           "capes": [{"id": "c1", "alias": "Migrator", "url": "http://textures.minecraft.net/texture/cape", "state": "INACTIVE"}]}).encode()
        with FakeWorker({PROFILE: (200, body)}) as w:
            s = skins.current()
        self.assertEqual(s, {"name": "Steve", "skin_url": "https://textures.minecraft.net/texture/abc", "variant": "slim",
                             "capes": [{"id": "c1", "alias": "Migrator", "active": False,
                                        "url": "https://textures.minecraft.net/texture/cape"}]})
        self.assertEqual(w.seen[0]["headers"]["Authorization"].split()[0], "Bearer")

    def test_upload_multipart_and_validation(self):
        with FakeWorker({PROFILE + "/skins": (200, b"{}")}) as w:
            skins.upload(png(64, 64), "slim")
        job = w.seen[0]
        self.assertEqual(job["method"], "POST")
        ctype = job["headers"]["Content-Type"]
        self.assertTrue(ctype.startswith("multipart/form-data; boundary="))
        body = base64.b64decode(job["body_b64"])
        self.assertIn(b'name="variant"\r\n\r\nslim', body)
        self.assertIn(b'name="file"; filename="skin.png"', body)
        self.assertIn(png(64, 64), body)
        for bad, variant in [(png(100, 100), "classic"), (b"GIF89a", "classic"), (png(64, 64), "huge")]:
            with self.assertRaises(ValueError):
                skins.upload(bad, variant)

    def test_reset_uses_delete(self):
        with FakeWorker({PROFILE + "/skins/active": (200, b"{}")}) as w:
            skins.reset()
        self.assertEqual(w.seen[0]["method"], "DELETE")

    def test_wear_or_hide_a_cape(self):
        with FakeWorker({PROFILE + "/capes/active": (200, b"{}")}) as w:
            skins.set_cape("c1")
            skins.set_cape(None)
        put, delete = w.seen
        self.assertEqual((put["method"], json.loads(base64.b64decode(put["body_b64"]))), ("PUT", {"capeId": "c1"}))
        self.assertEqual(put["headers"]["Content-Type"], "application/json")
        self.assertEqual(delete["method"], "DELETE")

    def test_needs_sign_in(self):
        import config
        cfg = config.load_config(game.CONFIG_PATH)
        cfg["email"] = None
        config.save_config(cfg, game.CONFIG_PATH)
        with self.assertRaises(ValueError) as cm:
            skins.current()
        self.assertIn("Sign in", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
