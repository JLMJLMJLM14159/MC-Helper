import gzip
import io
import tempfile
import time
import unittest
import zipfile
from pathlib import Path

from helpers import relay  # noqa: F401
import nbt
import packs
import worlds


def level_dat(name):
    root = nbt.Compound({"Data": nbt.Compound({"LevelName": nbt.String(name), "Time": nbt.Long(5)})})
    return gzip.compress(nbt.dumps(root))


class NbtTests(unittest.TestCase):
    def test_round_trip_all_kinds(self):
        root = nbt.Compound({
            "servers": nbt.List(nbt.COMPOUND, [nbt.Compound({"name": nbt.String("Hypixel"), "ip": nbt.String("mc.hypixel.net"),
                                                              "acceptTextures": nbt.Byte(1), "icon": nbt.String("AAAA")})]),
            "i": nbt.Int(-7), "s": nbt.Short(3), "f": nbt.Float(1.5), "d": nbt.Double(2.25),
            "ba": nbt.ByteArray(b"\x01\x02"), "ia": nbt.IntArray([1, 2]), "la": nbt.LongArray([3]),
            "empty": nbt.List(nbt.END, [])})
        data = nbt.dumps(root)
        self.assertEqual(nbt.loads(data), root)
        self.assertEqual(nbt.loads(gzip.compress(data)), root)  # gzip detected


class WorldsTests(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        p = packs.create_pack(self.g, "P", "1.21.1", "fabric", "x")
        self.folder = p["folder"]
        self.saves = self.g / "packs" / self.folder / "saves"
        w = self.saves / "New World"
        (w / "region").mkdir(parents=True)
        (w / "level.dat").write_bytes(level_dat("My Survival"))
        (w / "region" / "r.0.0.mca").write_bytes(b"x" * 1000)
        (w / "session.lock").write_bytes(b"lock")

    def test_list(self):
        ws = worlds.list_worlds(self.g, self.folder)
        self.assertEqual([(w["folder"], w["name"]) for w in ws], [("New World", "My Survival")])
        self.assertGreater(ws[0]["size"], 1000)
        self.assertIsNotNone(ws[0]["last_played"])

    def test_two_backups_in_one_second_both_kept(self):
        from unittest import mock
        fixed = worlds.datetime(2026, 12, 1, 10, 0, 0)
        with mock.patch.object(worlds, "datetime") as dt:
            dt.now.return_value = fixed
            dt.fromtimestamp = worlds.datetime.fromtimestamp
            a = worlds.backup(self.g, self.folder, "New World")
            b = worlds.backup(self.g, self.folder, "New World")
        self.assertNotEqual(a["file"], b["file"])
        self.assertEqual(len(worlds.list_backups(self.g, self.folder)), 2)
        self.assertEqual({x["world"] for x in worlds.list_backups(self.g, self.folder)}, {"New World"})

    def test_restore_refuses_zip_without_a_world(self):
        d = self.g / "backups" / self.folder
        d.mkdir(parents=True)
        with zipfile.ZipFile(d / "junk-20261201-100000.zip", "w") as z:
            z.writestr("stuff/readme.txt", "hi")
        with self.assertRaisesRegex(ValueError, "level.dat"):
            worlds.restore(self.g, self.folder, "junk-20261201-100000.zip")
        self.assertFalse(any(p.name.startswith("stuff") for p in self.saves.iterdir()))

    def test_backup_restore_never_overwrites(self):
        b = worlds.backup(self.g, self.folder, "New World")
        backups = worlds.list_backups(self.g, self.folder)
        self.assertEqual([x["file"] for x in backups], [b["file"]])
        with zipfile.ZipFile(self.g / "backups" / self.folder / b["file"]) as z:
            self.assertNotIn("New World/session.lock", z.namelist())
            self.assertIn("New World/region/r.0.0.mca", z.namelist())
        r = worlds.restore(self.g, self.folder, b["file"])
        self.assertEqual(r["folder"], "New World (restored 1)")
        self.assertTrue((self.saves / "New World (restored 1)" / "region" / "r.0.0.mca").is_file())
        self.assertTrue((self.saves / "New World" / "level.dat").is_file())

    def test_restore_rejects_zip_slip(self):
        dest = self.g / "backups" / self.folder
        dest.mkdir(parents=True)
        with zipfile.ZipFile(dest / "evil-20260101-000000.zip", "w") as z:
            z.writestr("evil/../../../../escape.txt", "x")
        with self.assertRaises(ValueError):
            worlds.restore(self.g, self.folder, "evil-20260101-000000.zip")
        self.assertFalse((self.g / "escape.txt").exists())
        with self.assertRaises(ValueError):
            worlds.restore(self.g, self.folder, "../x.zip")

    def test_delete_moves_to_deleted_worlds(self):
        dest = worlds.delete_world(self.g, self.folder, "New World")
        self.assertFalse((self.saves / "New World").exists())
        self.assertTrue((dest / "level.dat").is_file())
        self.assertEqual(dest.parent, self.g / "deleted-worlds")
        for bad in ["..", "../saves", "", "nope"]:
            with self.assertRaises(ValueError):
                worlds.delete_world(self.g, self.folder, bad)


class WorldsApiTests(unittest.TestCase):
    def test_routes(self):
        import server, packs_api, mods_api, game, tasks, worlds_api  # noqa: F401
        g = Path(tempfile.mkdtemp())
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = g, g / "config.json"
        mods_api.RUN = lambda fn: fn()
        __import__('helpers').reset_queue()
        tasks.finish()
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        packs_api.select(p["folder"])
        w = g / "packs" / p["folder"] / "saves" / "W"
        w.mkdir(parents=True)
        (w / "level.dat").write_bytes(level_dat("W"))
        call = lambda m, path, body=None: server.API[(m, path)]({}, body or {})
        self.assertEqual([x["folder"] for x in call("GET", "/api/worlds")[1]["worlds"]], ["W"])
        self.assertEqual(call("POST", "/api/worlds/backup", {"world": "W"})[0], 200)
        self.assertEqual(len(call("GET", "/api/worlds")[1]["backups"]), 1)
        game.STATE["busy"] = True
        try:
            self.assertEqual(call("POST", "/api/worlds/delete", {"world": "W"})[0], 400)
        finally:
            game.STATE["busy"] = False
        self.assertEqual(call("POST", "/api/worlds/delete", {"world": "W"})[0], 200)


if __name__ == "__main__":
    unittest.main()


class BadNbtTests(unittest.TestCase):
    def test_malformed_input_is_a_clean_error_quickly(self):
        import threading
        bad = [b'\x0a\x00\x00\x07\x00\x01a\xff\xff\xff\xf8',          # negative byte-array length
               b'\x0a\x00\x00\x08\x00\x01a\x00\x02\xe2\x82',          # truncated modified UTF-8
               gzip.compress(nbt.dumps(nbt.Compound({"a": nbt.Int(1)})))[:-6],  # truncated gzip
               b'', b'\x0a', b'\x0a\x00\x00\x63']                        # empty, cut, unknown tag
        for data in bad:
            out = {}
            t = threading.Thread(target=lambda: out.setdefault("e", self._load(data)), daemon=True)
            t.start()
            t.join(2)
            self.assertFalse(t.is_alive(), f"hung on {data!r}")
            self.assertIsInstance(out["e"], ValueError, data)

    def _load(self, data):
        try:
            nbt.loads(data)
        except Exception as e:
            return e
        return None

    def test_broken_level_dat_still_listed(self):
        g = Path(tempfile.mkdtemp())
        folder = packs.create_pack(g, "P", "1.21.1", "fabric", "x")["folder"]
        w = g / "packs" / folder / "saves" / "Broken"
        w.mkdir(parents=True)
        (w / "level.dat").write_bytes(b'\x1f\x8b\x08\x00garbage')
        self.assertEqual([x["name"] for x in worlds.list_worlds(g, folder)], ["Broken"])
