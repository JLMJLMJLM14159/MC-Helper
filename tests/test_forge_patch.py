import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from helpers import FakeWorker, relay  # noqa: F401
from portablemc.standard import Context, Watcher, VersionHandle
from portablemc.forge import ForgeVersion, _ForgePostInfo, _ForgePostProcessor
from portablemc.util import LibrarySpecifier

MAPPINGS_URL = "https://piston-data.mojang.com/v1/objects/abc/client.txt"


class ForgePatchTests(unittest.TestCase):

    def make(self):
        d = Path(tempfile.mkdtemp())
        v = ForgeVersion("1.20.1-47.3.0", context=Context(d, d / "work"))
        info = _ForgePostInfo(d / "tmp")
        out = d / "libraries" / "mappings.txt"
        info.variables["MOJMAPS"] = str(out)
        info.processors.append(_ForgePostProcessor(
            LibrarySpecifier.from_str("net.neoforged.installertools:installertools:2.1.2"), [],
            ["--task", "DOWNLOAD_MOJMAPS", "--version", "1.20.1", "--side", "client", "--output", "{MOJMAPS}"], {}))
        v._forge_post_info = info
        v._forge_installer_bytes = b"PK-installer"
        v._jvm_path = d / "java"
        v._jar_path = d / "client.jar"
        v._hierarchy = [VersionHandle("forge-1.20.1-47.3.0", d / "v1"), VersionHandle("1.20.1", d / "v2")]
        v._metadata = {"downloads": {"client_mappings": {"url": MAPPINGS_URL}}}
        v._download = lambda watcher: None
        return v, info, out, d

    def test_mojmaps_downloaded_through_relay_not_java(self):
        v, info, out, d = self.make()
        events = []

        class W(Watcher):
            def handle(self, e):
                events.append(e)

        with FakeWorker({MAPPINGS_URL: (200, b"mappings!")}) as w, \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("java must not run")):
            v._finalize_forge_internal(W())
        from portablemc.forge import ForgeProcessorProgressEvent
        steps = [(e.index, e.total) for e in events if isinstance(e, ForgeProcessorProgressEvent)]
        self.assertEqual(steps, [(1, 1)])
        self.assertEqual(out.read_bytes(), b"mappings!")
        self.assertEqual([j["url"] for j in w.seen], [MAPPINGS_URL])

    def test_installer_variables_set(self):
        v, info, out, d = self.make()
        info.processors.clear()
        v._finalize_forge_internal(Watcher())
        self.assertEqual(info.variables["ROOT"], str(d.absolute()))
        self.assertEqual(info.variables["LIBRARY_DIR"], str((d / "libraries").absolute()))
        self.assertEqual(info.variables["MINECRAFT_VERSION"], "1.20.1")
        installer = Path(info.variables["INSTALLER"])
        self.assertEqual(installer.parent, info.tmp_dir)   # temp dir, removed after install
        self.assertFalse(installer.exists())
        self.assertFalse((d / "work" / "bin").exists() and any((d / "work" / "bin").rglob("forge-installer.jar")))


if __name__ == "__main__":
    unittest.main()
