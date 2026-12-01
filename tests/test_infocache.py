import os
import tempfile
import time
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import infocache
import mods
from test_mods import FakeModrinth, P


class InfoCacheTests(unittest.TestCase):
    def setUp(self):
        self.mr = FakeModrinth()
        mods.SUBMIT = self.mr
        self.pack = Path(tempfile.mkdtemp())
        self.m = self.pack / "mods"
        self.m.mkdir()
        self.mr.add("sodium", "Sodium", "so-1", "sodium-1.jar", b"SO1")
        (self.m / "sodium-1.jar").write_bytes(b"SO1")
        (self.m / "handmade.jar").write_bytes(b"HM")

    def calls(self, path):
        return [u for _m, u in self.mr.calls if path in u]

    def test_names_icons_versions_remembered(self):
        # before anything is known, the quick list only has file names
        quick = {m["file"]: m for m in mods.list_local(self.pack, kind="mod")}
        self.assertTrue(quick["sodium-1.jar"]["pending"])
        mods.list_mods(self.m, **P)
        self.mr.calls.clear()
        quick = {m["file"]: m for m in mods.list_local(self.pack, kind="mod")}
        self.assertEqual(self.mr.calls, [], "the quick list never asks Modrinth")
        s = quick["sodium-1.jar"]
        self.assertEqual((s["title"], s["project_id"], s["version_number"], s["pending"], s["checking"]),
                         ("Sodium", "sodium", "so-1", False, True))
        self.assertEqual((quick["handmade.jar"]["pending"], quick["handmade.jar"]["project_id"]), (False, None))
        # the full list only asks for updates now
        mods.list_mods(self.m, **P)
        self.assertEqual(self.calls("/version_files?") + [u for u in self.calls("/v2/version_files") if not u.endswith("/update")], [])
        self.assertEqual(self.calls("/projects"), [])
        self.assertEqual(len(self.calls("/version_files/update")), 1)
        # browse's "Installed" marks need no lookup either
        self.mr.calls.clear()
        self.assertEqual(mods.installed_project_ids(self.pack, kind="mod"), {"sodium"})
        self.assertEqual(self.mr.calls, [])

    def test_changed_file_is_read_again(self):
        mods.list_mods(self.m, **P)
        self.mr.add("iris", "Iris", "i1", "iris.jar", b"IRIS")
        f = self.m / "sodium-1.jar"
        f.write_bytes(b"IRIS")
        os.utime(f, ns=(time.time_ns(), time.time_ns() + 5_000_000_000))
        quick = {m["file"]: m for m in mods.list_local(self.pack, kind="mod")}
        self.assertTrue(quick["sodium-1.jar"]["pending"], "new contents: not known yet")
        titles = {m["file"]: m["title"] for m in mods.list_mods(self.m, **P)}
        self.assertEqual(titles["sodium-1.jar"], "Iris")

    def test_survives_restart(self):
        mods.list_mods(self.m, **P)
        infocache.configure(infocache._file())  # forget what's in memory; read the file again
        self.mr.calls.clear()
        self.assertEqual(mods.list_local(self.pack, kind="mod")[1]["title"], "Sodium")
        self.assertEqual(self.mr.calls, [])


if __name__ == "__main__":
    unittest.main()
