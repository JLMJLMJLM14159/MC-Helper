import tempfile
import time
import unittest
from pathlib import Path

from helpers import relay  # noqa: F401
import crash

FORGE = """---- Minecraft Crash Report ----
// Who set us up the TNT?

Time: 2026-11-30 21:00:00
Description: Mod loading error has occurred

java.lang.Exception: Mod Loading has failed
\tat net.minecraftforge.logging.CrashReportExtender.dumpModLoadingCrashReport(CrashReportExtender.java:55)

-- Head --
Thread: Render thread
Suspected Mod:
\tCreate (create), Version: 0.5.1.f
\t\tIssue tracker URL: https://github.com/Creators-of-Create/Create/issues
\t\tat TRANSFORMER/create@0.5.1.f/com.simibubi.create.Create.<init>(Create.java:100)
Stacktrace:
\tat net.minecraftforge.fml.ModContainer.lambda$buildTransitionHandler$10(ModContainer.java:121)
"""

FABRIC = """---- Minecraft Crash Report ----
Description: Initializing game

java.lang.RuntimeException: Could not execute entrypoint stage 'client' due to errors, provided by 'sodium' at 'net.caffeinemc.mods.sodium.client.SodiumClientMod'!
\tat net.fabricmc.loader.impl.FabricLoaderImpl.lambda$invokeEntrypoints$2(FabricLoaderImpl.java:403)
Caused by: java.lang.NoSuchMethodError: 'void foo()'
\tat org.spongepowered.asm.mixin.transformer.MixinTransformer from mod iris
"""


class ParseTests(unittest.TestCase):
    def test_forge_report(self):
        c = crash.parse(FORGE)
        self.assertEqual(c["summary"], "Mod loading error has occurred")
        self.assertEqual(c["error"], "java.lang.Exception: Mod Loading has failed")
        self.assertEqual(c["mod_ids"], ["create"])

    def test_fabric_report(self):
        c = crash.parse(FABRIC)
        self.assertEqual(c["summary"], "Initializing game")
        self.assertIn("RuntimeException", c["error"])
        self.assertEqual(c["mod_ids"], ["sodium", "iris"])

    def test_match_installed_jars(self):
        d = Path(tempfile.mkdtemp())
        for n in ["create-1.20.1-0.5.1.f.jar", "sodium-fabric-0.6.0.jar", "iris-1.8.jar.disabled", "jei.jar"]:
            (d / n).write_bytes(b"x")
        self.assertEqual(crash.match_files(["create"], d), {"create": "create-1.20.1-0.5.1.f.jar"})
        self.assertEqual(crash.match_files(["sodium", "iris", "nope"], d), {"sodium": "sodium-fabric-0.6.0.jar", "iris": "iris-1.8.jar.disabled"})

    def test_find_new_report(self):
        d = Path(tempfile.mkdtemp())
        (d / "crash-reports").mkdir()
        old = d / "crash-reports" / "crash-old.txt"
        old.write_text(FORGE)
        started = time.time() + 1
        self.assertIsNone(crash.find_report(d, started))
        import os
        new = d / "crash-reports" / "crash-new-client.txt"
        new.write_text(FABRIC)
        os.utime(new, (started + 5, started + 5))
        self.assertEqual(crash.find_report(d, started), new)


if __name__ == "__main__":
    unittest.main()


class CrashFallbackTests(unittest.TestCase):
    def test_no_report_uses_only_this_runs_game_lines(self):
        import game
        import logbuf
        logbuf.add("game", "Caused by: java.lang.RuntimeException: OLD RUN ERROR")
        start = logbuf.add("helper", "Launching Minecraft")
        logbuf.add("game", "Caused by: java.lang.IllegalStateException: new run error")
        work = Path(tempfile.mkdtemp())
        game._check_crash(work, time.time(), 1, start)
        text = str(game.STATE["crash"])
        self.assertNotIn("OLD RUN", text)
        game.reset_state()
