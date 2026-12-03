import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit, parse_qs, urlencode

from helpers import relay
import config
import game
from portablemc.auth import AuthDatabase, MicrosoftAuthSession, OutdatedTokenError


def fake_jwt(payload):
    b = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode().rstrip("=")
    return f"x.{b}.y"


class GameTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        game.GAME_DIR = self.tmp / "game"
        game.CONFIG_PATH = self.tmp / "config.json"
        game.RUN = lambda fn: fn()  # run "background" work synchronously
        import packs_api
        packs_api.GAME_DIR = game.GAME_DIR
        packs_api.CONFIG_PATH = game.CONFIG_PATH
        game.reset_state()
        game.LOGIN.pending = None
        game._validated_at.clear()


class LoginTests(GameTestBase):

    def test_auth_url_params(self):
        url = game.LOGIN.start("me@example.com")
        parts = urlsplit(url)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}{parts.path}", "https://login.live.com/oauth20_authorize.srf")
        q = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.assertEqual(q["client_id"], "708e91b5-99f8-4a1d-80ec-e746cbb24771")
        self.assertEqual(q["redirect_uri"], "https://www.theorozier.fr/portablemc/auth")
        self.assertEqual(q["response_type"], "code id_token")
        self.assertEqual(q["scope"], "xboxlive.signin offline_access openid email")
        self.assertEqual(q["response_mode"], "fragment")
        self.assertEqual(q["state"], "port:7878")
        self.assertEqual(q["prompt"], "login")
        self.assertEqual(q["login_hint"], "me@example.com")
        self.assertEqual(q["nonce"], game.LOGIN.pending["nonce"])

    def test_start_rejects_empty_email(self):
        with self.assertRaises(ValueError):
            game.LOGIN.start("  ")

    def test_wrong_nonce_sets_error_and_skips_authenticate(self):
        game.LOGIN.start("me@example.com")
        called = []
        orig = MicrosoftAuthSession.authenticate
        MicrosoftAuthSession.authenticate = classmethod(lambda *a, **k: called.append(1))
        try:
            game.LOGIN.complete(urlencode({"code": "c", "id_token": fake_jwt({"nonce": "other", "email": "me@example.com"})}))
        finally:
            MicrosoftAuthSession.authenticate = orig
        self.assertEqual(called, [])
        self.assertIn("didn't match", game.STATE["error"])

    def test_microsoft_error_reported(self):
        game.LOGIN.start("me@example.com")
        game.LOGIN.complete(urlencode({"error": "access_denied", "error_description": "The user cancelled"}))
        self.assertIn("cancelled", game.STATE["error"])

    def test_complete_without_pending_is_ignored(self):
        game.LOGIN.complete("code=x&id_token=y")
        self.assertIsNone(game.STATE["error"])

    def test_pasted_full_url_is_accepted(self):
        nonce_holder = {}
        game.LOGIN.start("me@example.com")
        nonce = game.LOGIN.pending["nonce"]
        sess = MicrosoftAuthSession()
        sess.access_token, sess.username, sess.uuid = fake_jwt({"xuid": "1"}), "Steve", "u"
        sess.client_id, sess.refresh_token, sess.app_id, sess.redirect_uri, sess.xuid = "c" * 36, "r", "a", "r", "1"
        orig = MicrosoftAuthSession.authenticate
        MicrosoftAuthSession.authenticate = classmethod(lambda cls, *a: sess)
        try:
            pasted = "https://www.theorozier.fr/portablemc/auth#" + urlencode(
                {"code": "c", "id_token": fake_jwt({"nonce": nonce, "email": "ME@example.com"}), "state": "port:7878"})
            game.LOGIN.complete(pasted)
        finally:
            MicrosoftAuthSession.authenticate = orig
        self.assertIsNone(game.STATE["error"])
        self.assertEqual(game.account(), {"username": "Steve", "uuid": "u", "email": "me@example.com"})
        self.assertEqual(config.load_config(game.CONFIG_PATH)["email"], "me@example.com")


class PlayTests(GameTestBase):

    def _store_session(self, cls_patch):
        sess = MicrosoftAuthSession()
        sess.access_token, sess.username, sess.uuid = fake_jwt({"xuid": "1"}), "Steve", "u"
        sess.client_id, sess.refresh_token, sess.app_id, sess.redirect_uri, sess.xuid = "c" * 36, "r", "a", "r", "1"
        for k, v in cls_patch.items():
            setattr(sess, k, v)
        game.GAME_DIR.mkdir(parents=True, exist_ok=True)
        db = AuthDatabase(game.GAME_DIR / "portablemc_auth.json")
        db.put("me@example.com", sess)
        db.save()
        import packs
        p = packs.create_pack(game.GAME_DIR, "My Pack", "1.21.1", "fabric", "0.16.9")
        config.save_config({"memory": "4G", "email": "me@example.com", "pack": p["folder"]}, game.CONFIG_PATH)

    def test_play_without_extension(self):
        game.RELAY_CONNECTED = lambda: False
        game.play()
        self.assertIn("extension not connected", game.STATE["error"])

    def test_play_not_signed_in(self):
        game.RELAY_CONNECTED = lambda: True
        game.play()
        self.assertIn("Sign in", game.STATE["error"])

    def test_play_without_pack(self):
        game.RELAY_CONNECTED = lambda: True
        PlayTests._store_session(self, {})
        cfg = config.load_config(game.CONFIG_PATH)
        import shutil
        shutil.rmtree(game.GAME_DIR / "packs")
        game.play()
        self.assertEqual(game.STATE["error"], "Create a modpack first")

    def test_play_expired_session_refresh_fails(self):
        game.RELAY_CONNECTED = lambda: True
        self._store_session({})
        orig_v, orig_r = MicrosoftAuthSession.validate, MicrosoftAuthSession.refresh
        MicrosoftAuthSession.validate = lambda self: False

        def boom(self):
            raise OutdatedTokenError("expired")
        MicrosoftAuthSession.refresh = boom
        try:
            game.play()
        finally:
            MicrosoftAuthSession.validate, MicrosoftAuthSession.refresh = orig_v, orig_r
        self.assertEqual(game.STATE["error"], "Sign-in expired — click Sign in again")
        self.assertFalse(game.STATE["busy"])

    def test_play_installs_then_runs_with_memory(self):
        game.RELAY_CONNECTED = lambda: True
        self._store_session({})
        ran = {}

        class FakeEnv:
            # Like PortableMC: the Java program comes first, then its options.
            jvm_args = [r"C:\mc\game\jvm\java-runtime-delta\bin\javaw.exe", "-Dx=1"]
            def run(self, runner=None):
                ran["args"] = list(self.jvm_args)
                ran["runner"] = type(runner).__name__

        class FakeVersion:
            def __init__(self):
                self.auth_session = None
            def install(self, watcher=None):
                ran["session"] = self.auth_session.username
                return FakeEnv()

        orig_v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: True
        game.make_version = lambda pack, work_dir: ran.update(pack=pack["name"], work=work_dir) or FakeVersion()
        try:
            game.play()
        finally:
            MicrosoftAuthSession.validate = orig_v
        self.assertIsNone(game.STATE["error"])
        self.assertEqual(ran["session"], "Steve")
        self.assertTrue(ran["args"][0].endswith("javaw.exe"), "Java must stay first in the command")
        self.assertEqual(ran["args"][1], "-Xmx4G")
        self.assertEqual(ran["pack"], "My Pack")
        self.assertEqual(ran["runner"], "LogRunner")
        self.assertEqual(ran["work"].parent, game.GAME_DIR / "packs")
        self.assertIn("My Pack", game.STATE["status"])
        self.assertFalse(game.STATE["busy"])


@unittest.skipUnless(os.environ.get("LIVE") == "1", "live install test (downloads ~600 MB)")
class LiveInstallTests(unittest.TestCase):
    def test_fabric_install_through_relay(self):
        import urllib.request
        from helpers import FakeWorker
        from portablemc.standard import Context
        from portablemc.fabric import FabricVersion

        class NetWorker(FakeWorker):
            def _run(self):
                import threading
                def do(job):
                    body = base64.b64decode(job["body_b64"]) if job["body_b64"] else None
                    req = urllib.request.Request(job["url"], body, job["headers"], method=job["method"])
                    try:
                        with urllib.request.urlopen(req, timeout=300) as r:
                            self.relay.complete(job["id"], r.status, dict(r.headers), r.read())
                    except urllib.error.HTTPError as e:
                        self.relay.complete(job["id"], e.code, dict(e.headers), e.read())
                    except Exception as e:
                        self.relay.fail(job["id"], str(e))
                while not self._stop.is_set():
                    job = self.relay.next_job(0.2)
                    if job:
                        threading.Thread(target=do, args=(job,), daemon=True).start()

        d = Path(os.environ.get("LIVE_DIR") or tempfile.mkdtemp())
        with NetWorker({}):
            v = FabricVersion.with_fabric(config.MC_VERSION, context=Context(d, d))
            v.set_auth_offline("Test", None)  # install only; never launched
            env = v.install()
        self.assertTrue(any("fabric" in a for a in env.game_args + env.jvm_args + [env.main_class]))
        self.assertTrue((d / "versions").is_dir())


if __name__ == "__main__":
    unittest.main()


class FinalReviewGameTests(GameTestBase):

    def test_callback_error_does_not_cancel_pending_sign_in(self):
        game.LOGIN.start("me@example.com")
        game.LOGIN.complete(urlencode({"error": "access_denied", "error_description": "evil"}), from_callback=True)
        self.assertIsNotNone(game.LOGIN.pending)

    def test_download_error_is_summarised(self):
        from portablemc.standard import DownloadError
        from portablemc.download import DownloadEntry
        game.RELAY_CONNECTED = lambda: True
        PlayTests._store_session(self, {})
        errs = [(DownloadEntry(f"https://x.test/{i}", Path(f"/tmp/{i}")), "connection", None) for i in range(500)]

        class V:
            auth_session = None
            def install(self, watcher=None):
                raise DownloadError(errs)

        orig_v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: True
        game.make_version = lambda pack, work_dir: V()
        try:
            game.play()
        finally:
            MicrosoftAuthSession.validate = orig_v
        self.assertIn("500 files", game.STATE["error"])
        self.assertNotIn("DownloadEntry", game.STATE["error"])
        self.assertLess(len(game.STATE["error"]), 200)


class LoaderProgressTests(GameTestBase):
    def test_forge_steps_show_on_bar(self):
        from portablemc.forge import ForgeProcessorProgressEvent, ForgeInstallerDownloadEvent
        w = game._Progress("NeoForge")
        w.handle(ForgeInstallerDownloadEvent())
        self.assertEqual(game.STATE["status"], "Getting the NeoForge installer…")
        w.handle(ForgeProcessorProgressEvent(3, 8, "patch_binary"))
        self.assertEqual(game.STATE["status"], "Setting up NeoForge — step 3 of 8")
        self.assertAlmostEqual(game.STATE["progress"], 3 / 8)


class ByteGameTests(GameTestBase):
    def test_download_start_sets_game_meter_and_state_shows_bytes(self):
        from portablemc.standard import DownloadStartEvent
        game._Progress("Fabric").handle(DownloadStartEvent(8, 4000, 1_000_000_000))
        relay.GAME_METER.update("j", 250_000_000)
        state = game._state()
        self.assertEqual((state["bytes"]["done"], state["bytes"]["total"]), (250_000_000, 1_000_000_000))


class PackSettingsPlayTests(GameTestBase):
    def test_play_uses_pack_settings_and_records_play_time(self):
        import packs, packs_api, time as _t
        game.RELAY_CONNECTED = lambda: True
        PlayTests._store_session(self, {})
        folder = config.load_config(game.CONFIG_PATH)["pack"]
        d = packs.pack_dir(game.GAME_DIR, folder)
        data = packs._read(d)
        data["settings"] = {"memory": "6G", "jvm_args": "-XX:+UseZGC -Dfoo=1", "width": 1280, "height": 720}
        packs._write(d, data)
        ran = {}

        class FakeEnv:
            jvm_args = ["/game/jvm/java-runtime-delta/bin/java", "-Dx=1"]
            game_args = []
            def run(self, runner=None):
                ran["args"] = list(self.jvm_args)
                ran["game_args"] = list(self.game_args)
                _t.sleep(1.1)

        class FakeVersion:
            auth_session = None
            resolution = None
            def install(self, watcher=None):
                ran["resolution"] = self.resolution
                return FakeEnv()

        orig_v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: True
        game.make_version = lambda pack, work_dir: FakeVersion()
        try:
            game.play()
        finally:
            MicrosoftAuthSession.validate = orig_v
        self.assertIsNone(game.STATE["error"])
        self.assertEqual(ran["args"][:4], ["/game/jvm/java-runtime-delta/bin/java", "-Xmx6G", "-XX:+UseZGC", "-Dfoo=1"])
        self.assertEqual(ran["resolution"], (1280, 720))
        # the game's own Mojang requests (joining servers, skins) go through MC Helper
        self.assertTrue(any(a.startswith("-Dminecraft.api.session.host=http://127.0.0.1:") for a in ran["args"]))
        self.assertEqual(ran["args"][-1], "-Dx=1", "PortableMC's own options stay after ours")
        import mcapi
        self.assertEqual(ran["game_args"][-4:], ["--proxyHost", "127.0.0.1", "--proxyPort", str(mcapi.socks_port(config.PORT))],
                         "the game's proxy is MC Helper's SOCKS proxy")
        stats = packs._read(d)["stats"]
        self.assertGreaterEqual(stats["play_seconds"], 1)
        self.assertIsNotNone(stats["last_played"])


class AccountsTests(GameTestBase):
    def _second(self, username="Alex", email="alt@example.com"):
        sess = MicrosoftAuthSession()
        sess.access_token, sess.username, sess.uuid = fake_jwt({"xuid": "2"}), username, "u2"
        sess.client_id, sess.refresh_token, sess.app_id, sess.redirect_uri, sess.xuid = "c" * 36, "r", "a", "r", "2"
        db = AuthDatabase(game.GAME_DIR / "portablemc_auth.json")
        db.load()
        db.put(email, sess)
        db.save()

    def test_list_switch_and_forget(self):
        PlayTests._store_session(self, {})
        self._second()
        self.assertEqual([(a["username"], a["current"]) for a in game.accounts()], [("Steve", True), ("Alex", False)])
        orig = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: True
        try:
            self.assertEqual(game.use_account("alt@example.com"), {"ok": True, "username": "Alex"})
        finally:
            MicrosoftAuthSession.validate = orig
        self.assertEqual(game.account()["username"], "Alex")
        self.assertEqual(game.accounts()[0]["email"], "alt@example.com")
        game.forget_account("alt@example.com")
        self.assertIsNone(game.account(), "forgetting the current account signs out")
        self.assertEqual([a["username"] for a in game.accounts()], ["Steve"])

    def test_expired_sign_in_asks_for_microsoft_again(self):
        PlayTests._store_session(self, {})
        self._second()
        orig_v, orig_r = MicrosoftAuthSession.validate, MicrosoftAuthSession.refresh
        MicrosoftAuthSession.validate = lambda self: False

        def expired(self):
            raise game.AuthError("expired")
        MicrosoftAuthSession.refresh = expired
        try:
            self.assertEqual(game.use_account("alt@example.com"), {"needs_sign_in": True})
        finally:
            MicrosoftAuthSession.validate, MicrosoftAuthSession.refresh = orig_v, orig_r
        self.assertEqual(game.account()["username"], "Steve", "still on the old account")
        self.assertEqual(game.use_account("nobody@example.com"), {"needs_sign_in": True})


class FastRelaunchTests(GameTestBase):
    def test_sign_in_checked_once_for_quick_relaunches(self):
        game.RELAY_CONNECTED = lambda: True
        PlayTests._store_session(self, {})
        calls = []

        class FakeEnv:
            jvm_args = ["java"]
            game_args = []
            def run(self, runner=None):
                pass

        class FakeVersion:
            auth_session = None
            resolution = None
            def install(self, watcher=None):
                return FakeEnv()
        orig_v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: calls.append(1) or True
        game.make_version = lambda pack, work_dir: FakeVersion()
        try:
            game.play()
            game.play()
            self.assertEqual(len(calls), 1, "second Play within 10 minutes skips the check")
            game._validated_at[next(iter(game._validated_at))] -= game.VALIDATE_REUSE_SECONDS + 1
            game.play()
            self.assertEqual(len(calls), 2)
        finally:
            MicrosoftAuthSession.validate = orig_v


class CrashPlayTests(GameTestBase):
    def test_crash_after_play_is_reported(self):
        import packs, time as _t, os
        game.RELAY_CONNECTED = lambda: True
        PlayTests._store_session(self, {})
        folder = config.load_config(game.CONFIG_PATH)["pack"]
        work = packs.pack_dir(game.GAME_DIR, folder)
        (work / "mods" / "create-0.5.jar").write_bytes(b"x")

        class FakeEnv:
            jvm_args = []
            def run(self, runner=None):
                (work / "crash-reports").mkdir(exist_ok=True)
                r = work / "crash-reports" / "crash-2026-client.txt"
                r.write_text("Description: Mod loading error has occurred\n\njava.lang.Exception: boom\nSuspected Mod:\n\tCreate (create), Version: 0.5\n")
                runner.exit_code = 1

        class FakeVersion:
            auth_session = None
            resolution = None
            def install(self, watcher=None):
                return FakeEnv()

        orig_v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: True
        game.make_version = lambda pack, work_dir: FakeVersion()
        try:
            game.play()
        finally:
            MicrosoftAuthSession.validate = orig_v
        c = game.STATE["crash"]
        self.assertEqual(c["summary"], "Mod loading error has occurred")
        self.assertEqual(c["suspects"], [{"id": "create", "file": "create-0.5.jar"}])
        self.assertEqual(c["file"], "crash-2026-client.txt")
        self.assertIn("crashed", game.STATE["status"].lower())
        self.assertIn("boom", game.crash_report_text())


class JvmArgsTests(unittest.TestCase):
    def test_windows_paths_and_quotes(self):
        self.assertEqual(game.split_jvm_args(r'-Dfoo=C:\a\b -Xss2M'), [r'-Dfoo=C:\a\b', '-Xss2M'])
        self.assertEqual(game.split_jvm_args(r'"-Dp=C:\Program Files\x" -XX:+UseZGC'), [r'-Dp=C:\Program Files\x', '-XX:+UseZGC'])
        self.assertEqual(game.split_jvm_args('  '), [])
        with self.assertRaises(ValueError):
            game.split_jvm_args('"-Dunclosed')

    def test_bad_quotes_rejected_when_saving(self):
        import packs
        with self.assertRaises(packs.PackError):
            packs.clean_settings({"jvm_args": '"-Dunclosed'})


class FileCountTests(GameTestBase):
    def test_download_progress_counts_files(self):
        from portablemc.standard import DownloadStartEvent, DownloadProgressEvent, DownloadCompleteEvent
        w = game._Progress("Fabric")
        w.handle(DownloadStartEvent(16, 4084, 1_000_000_000))
        self.assertEqual(game.STATE["files"], {"done": 0, "total": 4084})
        w.handle(DownloadProgressEvent(0, 1203, None, 10, 0.0, True))
        self.assertEqual(game.STATE["files"], {"done": 1203, "total": 4084})
        w.handle(DownloadCompleteEvent())
        self.assertIsNone(game.STATE["files"])


class StopTests(GameTestBase):
    def tearDown(self):
        relay.RELAY.reset_cancel()

    def test_stop_during_install_ends_as_stopped_not_error(self):
        game.RELAY_CONNECTED = lambda: True
        PlayTests._store_session(self, {})
        from portablemc.standard import DownloadError

        class FakeVersion:
            auth_session = None
            resolution = None
            def install(self, watcher=None):
                game.stop()  # the user presses Stop while files download
                raise DownloadError([])

        orig_v = MicrosoftAuthSession.validate
        MicrosoftAuthSession.validate = lambda self: True
        game.make_version = lambda pack, work_dir: FakeVersion()
        try:
            game.play()
        finally:
            MicrosoftAuthSession.validate = orig_v
        self.assertIsNone(game.STATE["error"])
        self.assertEqual(game.STATE["status"], "Stopped")
        self.assertFalse(game.STATE["busy"])

    def test_play_clears_an_old_stop(self):
        relay.RELAY.cancel_all()
        game.RELAY_CONNECTED = lambda: True
        game.play()  # not signed in: fails for that reason, but must reset the stop first
        self.assertFalse(relay.RELAY.cancelled())

    def test_stop_closes_running_game(self):
        import sys, time
        r = game.LogRunner()
        p = r.process_create([sys.executable, "-c", "import time; print('running', flush=True); time.sleep(60)"], Path("."))
        game.CURRENT_RUNNER[0] = r
        game.STATE["running"] = True
        t = time.time()
        game.stop()
        r.process_wait(p)
        self.assertLess(time.time() - t, 15)
        self.assertIsNotNone(p.returncode)


class StopRouteTests(unittest.TestCase):
    def test_stop_route_and_content_task_marked_stopped(self):
        import server, mods_api, tasks, mods
        mods_api.RUN = lambda fn: fn()
        __import__('helpers').reset_queue()
        tasks.finish()

        def work(progress):
            relay.RELAY.cancel_all()
            raise mods.ModError("Stopped")
        status, _ = mods_api._background("Installing…", work)
        snap = tasks.snapshot()
        self.assertEqual((snap["error"], snap["stopped"]), (None, True))
        self.assertEqual(server.API[("POST", "/api/stop")]({}, {})[0], 200)
        relay.RELAY.reset_cancel()
