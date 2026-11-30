import json
import tempfile
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
from test_mods import FakeModrinth
import mods
import details
import packs


class DetailsTests(unittest.TestCase):
    def setUp(self):
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"S1")
        self.mr.add("sodium", "Sodium", "so-2-beta", "sodium-2b.jar", b"S2", loaders=("fabric", "neoforge"))
        self.mr.add("sodium", "Sodium", "so-3", "sodium-3.jar", b"S3", game_versions=("26.3",))
        self.mr.add("api", "Fabric API", "api-1", "fabric-api-1.jar", b"A1")

    def test_project_details(self):
        p = details.project("sodium")
        self.assertEqual((p["title"], p["body"], p["members"]), ("Sodium", "# Hello\n**bold**", [{"username": "alice", "role": "Owner"}]))
        self.assertEqual(p["loaders"], ["fabric", "neoforge"])
        self.assertIn("26.3", p["game_versions"])

    def test_versions_filters_and_pages(self):
        all_v = details.versions("sodium")
        self.assertEqual([v["version_number"] for v in all_v["items"]], ["so-3", "so-2-beta", "so-1"])
        self.assertEqual(all_v["items"][0]["changelog"], "Changes in so-3")
        self.assertEqual(details.versions("sodium", channel="beta")["total"], 1)
        self.assertEqual([v["version_number"] for v in details.versions("sodium", loader="neoforge")["items"]], ["so-2-beta"])
        self.assertEqual([v["version_number"] for v in details.versions("sodium", mc="1.21.1")["items"]], ["so-2-beta", "so-1"])
        for i in range(25):
            self.mr.add("big", "Big", f"b{i}", f"b{i}.jar", b"x")
        p2 = details.versions("big", page=2)
        self.assertEqual((p2["page"], p2["pages"], len(p2["items"])), (2, 2, 5))

    def test_install_specific_version_replaces_old_file(self):
        d = Path(tempfile.mkdtemp())
        mods.install(d / "mods", "sodium", mc_version="1.21.1", loader="fabric")
        self.assertEqual(sorted(p.name for p in (d / "mods").iterdir()), ["sodium-2b.jar"])
        r = details.install_version(d, "so-1", kind="mod", mc_version="1.21.1", loader="fabric")
        self.assertEqual(r["added"], ["sodium-1.jar"])
        self.assertEqual(sorted(p.name for p in (d / "mods").iterdir()), ["sodium-1.jar"])

    def test_included_mods_of_modpack(self):
        self.mr.add("pk", "Pack", "pk1", "p.mrpack", b"P", kind="modpack")
        self.mr.versions["pk"][0]["dependencies"] = [{"project_id": "sodium", "dependency_type": "embedded"},
                                                     {"project_id": "api", "dependency_type": "embedded"}]
        self.assertEqual(sorted(m["title"] for m in details.included("pk")), ["Fabric API", "Sodium"])

    def test_pins_saved_in_pack(self):
        g = Path(tempfile.mkdtemp())
        p = packs.create_pack(g, "P", "1.21.1", "fabric", "x")
        d = packs.pack_dir(g, p["folder"])
        details.set_pin(d, "sodium", "so-1")
        self.assertEqual(details.pins(d), {"sodium": "so-1"})
        details.set_pin(d, "sodium", None)
        self.assertEqual(details.pins(d), {})


class VendorRouteTests(unittest.TestCase):
    def test_vendor_files_served(self):
        import http.client, threading, server
        srv = server.make_server(port=0)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        try:
            for name, ok in [("marked.umd.js", 200), ("purify.min.js", 200), ("../server.py", 404), ("evil.js", 404)]:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                c.request("GET", f"/vendor/{name}", headers={"Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                r.read()
                self.assertEqual(r.status, ok, name)
        finally:
            srv.shutdown()


if __name__ == "__main__":
    unittest.main()


class DependencyTests(unittest.TestCase):
    def test_dependencies_of_newest_version(self):
        mr = FakeModrinth()
        mods.SUBMIT = mr
        mr.add("api", "Fabric API", "a1", "a.jar", b"A")
        mr.add("sodium", "Sodium", "s1", "s.jar", b"S")
        mr.add("iris", "Iris", "i1", "i.jar", b"I")
        mr.versions["iris"][0]["dependencies"] = [{"project_id": "sodium", "dependency_type": "required"},
                                                 {"project_id": "api", "dependency_type": "optional"}]
        deps = details.dependencies("iris")
        self.assertEqual([(d["title"], d["type"]) for d in deps], [("Sodium", "required"), ("Fabric API", "optional")])


class DisabledCopyTests(unittest.TestCase):
    def test_install_version_replaces_turned_off_copy(self):
        mr = FakeModrinth()
        mods.SUBMIT = mr
        mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"S1")
        mr.add("sodium", "Sodium", "so-2", "sodium-2.jar", b"S2")
        d = Path(tempfile.mkdtemp())
        (d / "mods").mkdir()
        (d / "mods" / "sodium-2.jar.disabled").write_bytes(b"S2")
        details.install_version(d, "so-1", kind="mod", mc_version="1.21.1", loader="fabric")
        self.assertEqual(sorted(p.name for p in (d / "mods").iterdir()), ["sodium-1.jar"])
