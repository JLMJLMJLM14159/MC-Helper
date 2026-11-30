import base64
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import nbt
import packs
import shots
import servers_dat


class Base(unittest.TestCase):
    def setUp(self):
        self.g = Path(tempfile.mkdtemp())
        self.folder = packs.create_pack(self.g, "P", "1.21.1", "fabric", "x")["folder"]
        self.d = self.g / "packs" / self.folder


class ScreenshotTests(Base):
    def test_list_get_delete(self):
        (self.d / "screenshots").mkdir()
        (self.d / "screenshots" / "2026-11-30_10.00.00.png").write_bytes(b"\x89PNGa")
        (self.d / "screenshots" / "2026-11-30_11.00.00.png").write_bytes(b"\x89PNGb")
        (self.d / "screenshots" / "notes.txt").write_text("x")
        self.assertEqual([s["file"] for s in shots.list_shots(self.g, self.folder)],
                         ["2026-11-30_11.00.00.png", "2026-11-30_10.00.00.png"])
        self.assertEqual(shots.get_shot(self.g, self.folder, "2026-11-30_10.00.00.png"), b"\x89PNGa")
        for bad in ["../pack.json", "notes.txt", "missing.png", ""]:
            with self.assertRaises(ValueError):
                shots.get_shot(self.g, self.folder, bad)
        shots.delete_shot(self.g, self.folder, "2026-11-30_10.00.00.png")
        self.assertEqual(len(shots.list_shots(self.g, self.folder)), 1)


class ServersTests(Base):
    def test_add_edit_move_remove_and_keep_unknown_fields(self):
        root = nbt.Compound({"servers": nbt.List(nbt.COMPOUND, [nbt.Compound({
            "name": nbt.String("Hypixel"), "ip": nbt.String("mc.hypixel.net"), "icon": nbt.String("ICONDATA"),
            "acceptTextures": nbt.Byte(1)})])})
        (self.d / "servers.dat").write_bytes(nbt.dumps(root))
        self.assertEqual(servers_dat.list_servers(self.g, self.folder), [{"index": 0, "name": "Hypixel", "ip": "mc.hypixel.net"}])
        servers_dat.add(self.g, self.folder, "Friends", "192.168.1.5:25565")
        servers_dat.update(self.g, self.folder, 0, "Hypixel!", "mc.hypixel.net")
        servers_dat.move(self.g, self.folder, 1, -1)
        self.assertEqual([s["name"] for s in servers_dat.list_servers(self.g, self.folder)], ["Friends", "Hypixel!"])
        raw = nbt.loads((self.d / "servers.dat").read_bytes())
        hyp = raw.value["servers"].value[1].value
        self.assertEqual((hyp["icon"].value, hyp["acceptTextures"].value), ("ICONDATA", 1))
        servers_dat.remove(self.g, self.folder, 0)
        self.assertEqual([s["name"] for s in servers_dat.list_servers(self.g, self.folder)], ["Hypixel!"])

    def test_new_file_and_validation(self):
        self.assertEqual(servers_dat.list_servers(self.g, self.folder), [])
        servers_dat.add(self.g, self.folder, "Local", "localhost")
        self.assertEqual(servers_dat.list_servers(self.g, self.folder)[0]["ip"], "localhost")
        for name, ip in [("", "x"), ("ok", ""), ("ok", "a b"), ("x" * 200, "ip")]:
            with self.assertRaises(ValueError):
                servers_dat.add(self.g, self.folder, name, ip)
        with self.assertRaises(ValueError):
            servers_dat.remove(self.g, self.folder, 5)


class ExtrasApiTests(Base):
    def test_routes(self):
        import server, packs_api, extras_api, game  # noqa: F401
        packs_api.GAME_DIR, packs_api.CONFIG_PATH = self.g, self.g / "config.json"
        packs_api.select(self.folder)
        (self.d / "screenshots").mkdir()
        (self.d / "screenshots" / "a.png").write_bytes(b"\x89PNGa")
        call = lambda m, path, body=None, q=None: server.API[(m, path)](q or {}, body or {})
        self.assertEqual([s["file"] for s in call("GET", "/api/screenshots")[1]["shots"]], ["a.png"])
        self.assertEqual(base64.b64decode(call("GET", "/api/screenshot", q={"file": "a.png"})[1]["png_b64"]), b"\x89PNGa")
        self.assertEqual(call("POST", "/api/servers/add", {"name": "S", "ip": "s.net"})[0], 200)
        self.assertEqual(call("GET", "/api/servers")[1]["servers"][0]["name"], "S")
        game.STATE["busy"] = True
        try:
            self.assertEqual(call("POST", "/api/servers/add", {"name": "T", "ip": "t.net"})[0], 400)
        finally:
            game.STATE["busy"] = False


if __name__ == "__main__":
    unittest.main()
