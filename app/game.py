"""Microsoft sign-in (PortableMC's own app) and installing + launching Minecraft."""
import threading
import time
import uuid
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlencode

import config
import logbuf
import loaders
import packs_api
import relay
from server import api, AUTH_CALLBACK, STATE_PROVIDERS

from portablemc.auth import AuthDatabase, AuthError, DoesNotOwnMinecraftError, MicrosoftAuthSession
from portablemc.http import HttpError
from portablemc.standard import (DownloadCompleteEvent, DownloadError, DownloadProgressEvent,
                                 DownloadStartEvent, VersionLoadingEvent, Watcher)

# PortableMC's own Microsoft app (from portablemc/cli/__init__.py) — sign-in is done by
# PortableMC's code; we only open the page in Firefox and receive the answer.
APP_ID = "708e91b5-99f8-4a1d-80ec-e746cbb24771"
REDIRECT_URI = "https://www.theorozier.fr/portablemc/auth"

GAME_DIR = config.GAME_DIR
CONFIG_PATH = config.CONFIG_FILE

# Replaced in tests.
RUN = lambda fn: threading.Thread(target=fn, daemon=True).start()  # noqa: E731
RELAY_CONNECTED = lambda: relay.RELAY.connected()  # noqa: E731

_lock = threading.Lock()
STATE: dict = {}


def reset_state() -> None:
    STATE.clear()
    STATE.update(busy=False, status="", progress=None, error=None, crash=None, files=None, running=False)


_crash_path = [None]


def crash_report_text() -> str:
    p = _crash_path[0]
    try:
        return p.read_text(encoding="utf-8", errors="replace") if p else ""
    except OSError:
        return ""


def _check_crash(work_dir: Path, started: float, exit_code, log_from: int = 0) -> None:
    import crash
    report = crash.find_report(work_dir, started)
    if report is None and exit_code in (0, None):
        _crash_path[0] = None
        _set(status=f"Minecraft closed ({work_dir.name})", crash=None)
        return
    if report is not None:
        _crash_path[0] = report
        info = crash.parse(report.read_text(encoding="utf-8", errors="replace"))
    else:
        _crash_path[0] = None
        tail = [l["text"] for l in logbuf.since(log_from) if l["source"] == "game"][-200:]  # this run only
        info = crash.parse("\n".join(tail))
    found = crash.match_files(info["mod_ids"], work_dir / "mods")
    suspects = [{"id": m, "file": found.get(m)} for m in info["mod_ids"]]
    _set(status="Minecraft crashed — see the crash details",
         crash={"file": report.name if report else None, "summary": info["summary"], "error": info["error"],
                "suspects": suspects, "exit_code": exit_code})
    logbuf.add("helper", f"Minecraft crashed: {info['summary'] or info['error'] or 'exit code ' + str(exit_code)}", "error")


reset_state()


def _set(**kw) -> None:
    with _lock:
        changed_status = kw.get("status") and kw["status"] != STATE.get("status")
        STATE.update(kw)
    if kw.get("error"):
        logbuf.add("helper", kw["error"], "error")
    elif changed_status:
        logbuf.add("helper", kw["status"])


from portablemc.standard import StandardRunner  # noqa: E402


def split_jvm_args(text: str) -> list:
    """Split Java options on spaces; double quotes group a part with spaces. Backslashes are
    kept as-is (Windows paths), unlike shlex's POSIX rules."""
    out, cur, quoted, has = [], [], False, False
    for ch in text or "":
        if ch == '"':
            quoted, has = not quoted, True
        elif ch.isspace() and not quoted:
            if has:
                out.append("".join(cur))
            cur, has = [], False
        else:
            cur.append(ch)
            has = True
    if quoted:
        raise ValueError("Java options have an unclosed double quote")
    if has:
        out.append("".join(cur))
    return out


class LogRunner(StandardRunner):
    """Runs Minecraft and copies its output into the log (and the black window)."""

    exit_code = 0
    process = None   # kept so the Stop button can close the game

    def process_create(self, args, work_dir):
        import subprocess
        self.process = subprocess.Popen(args, cwd=work_dir, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                        text=True, encoding="utf-8", errors="replace", bufsize=1)
        return self.process

    def process_wait(self, process) -> None:
        try:
            for line in process.stdout:
                line = line.rstrip("\r\n")
                print(line)
                logbuf.add("game", line, "error" if "/ERROR]" in line or "Exception" in line else "info")
            process.wait()
            self.exit_code = process.returncode
        except KeyboardInterrupt:
            process.kill()
            process.wait()


def _db() -> AuthDatabase:
    GAME_DIR.mkdir(parents=True, exist_ok=True)
    db = AuthDatabase(GAME_DIR / "portablemc_auth.json")
    db.load()
    return db


def _email() -> Optional[str]:
    return config.load_config(CONFIG_PATH).get("email")


def account() -> Optional[dict]:
    email = _email()
    if not email:
        return None
    sess = _db().get(email, MicrosoftAuthSession)
    return {"username": sess.username, "uuid": sess.uuid, "email": email} if sess else None


def accounts() -> list:
    """Every Microsoft account signed in before: [{email, username, current}]."""
    db = _db()
    current = (_email() or "").casefold()
    sessions = db.sessions.get(MicrosoftAuthSession.db_type) or {}
    return sorted(({"email": e, "username": getattr(s, "username", "") or e, "current": e == current}
                   for e, s in sessions.items()), key=lambda a: (not a["current"], a["username"].lower()))


def use_account(email: str) -> dict:
    """Switch to an account signed in before, refreshing its sign-in through Firefox.
    {"ok": True}, or {"needs_sign_in": True} when Microsoft wants the password again."""
    email = (email or "").strip()
    db = _db()
    sess = db.get(email, MicrosoftAuthSession) if email else None
    if sess is None:
        return {"needs_sign_in": True}
    try:
        if not sess.validate():
            sess.refresh()
            db.save()
    except AuthError:
        return {"needs_sign_in": True}
    except HttpError as e:
        if e.res.status == 0:
            raise ValueError(_friendly(e, "Couldn't check the sign-in"))
        return {"needs_sign_in": True}
    cfg = config.load_config(CONFIG_PATH)
    cfg["email"] = email
    config.save_config(cfg, CONFIG_PATH)
    _validated_at[email] = time.time()
    _set(status=f"Signed in as {sess.username}", error=None)
    return {"ok": True, "username": sess.username}


def forget_account(email: str) -> None:
    db = _db()
    sessions = db.sessions.get(MicrosoftAuthSession.db_type) or {}
    sessions.pop((email or "").casefold(), None)
    db.save()
    cfg = config.load_config(CONFIG_PATH)
    if (cfg.get("email") or "").casefold() == (email or "").casefold():
        cfg["email"] = None
        config.save_config(cfg, CONFIG_PATH)


class Login:
    def __init__(self) -> None:
        self.pending: Optional[dict] = None

    def start(self, email: str) -> str:
        email = (email or "").strip()
        if not email or "@" not in email:
            raise ValueError("Enter the email of your Microsoft account")
        nonce = uuid.uuid4().hex
        self.pending = {"email": email, "nonce": nonce}
        _set(error=None, status="Waiting for you to sign in in the Microsoft tab…")
        return "https://login.live.com/oauth20_authorize.srf?" + urlencode({
            "client_id": APP_ID,
            "redirect_uri": REDIRECT_URI,
            "response_type": "code id_token",
            "scope": "xboxlive.signin offline_access openid email",
            "login_hint": email,
            "nonce": nonce,
            "state": f"port:{config.PORT}",
            "prompt": "login",
            "response_mode": "fragment",
        })

    def complete(self, query: str, from_callback: bool = False) -> None:
        """Receive the sign-in result: a query string, or a pasted URL containing one.

        `from_callback` results arrive on an unauthenticated URL any web page can load, so
        an error from there is shown but doesn't cancel the sign-in in progress."""
        pending = self.pending
        if pending is None:
            return
        text = (query or "").strip()
        for sep in ("#", "?"):
            if sep in text:
                text = text.split(sep, 1)[1]
        qs = {k: v[0] for k, v in parse_qs(text).items()}
        if "error" in qs:
            if not from_callback:
                self.pending = None
            _set(status="", error="Sign-in failed: " + qs.get("error_description", qs["error"]))
            return
        if "code" not in qs or "id_token" not in qs:
            _set(error="That doesn't look like the sign-in result — try signing in again")
            return
        try:
            ok = MicrosoftAuthSession.check_token_id(qs["id_token"], pending["email"], pending["nonce"])
        except Exception:
            ok = False
        if not ok:
            self.pending = None
            _set(status="", error="Sign-in didn't match (did you sign in with a different email?) — try again")
            return
        self.pending = None
        _set(status="Finishing sign-in through Firefox…", error=None)
        RUN(lambda: self._finish(pending["email"], qs["code"]))

    def _finish(self, email: str, code: str) -> None:
        try:
            db = _db()
            sess = MicrosoftAuthSession.authenticate(db.get_client_id(), APP_ID, code, REDIRECT_URI)
            db.put(email, sess)
            db.save()
            cfg = config.load_config(CONFIG_PATH)
            cfg["email"] = email
            config.save_config(cfg, CONFIG_PATH)
            _set(status=f"Signed in as {sess.username}", error=None)
        except DoesNotOwnMinecraftError:
            _set(status="", error="This Microsoft account doesn't own Minecraft: Java Edition")
        except (AuthError, HttpError) as e:
            _set(status="", error=_friendly(e, "Sign-in failed"))


LOGIN = Login()


def _friendly(e: Exception, prefix: str) -> str:
    if isinstance(e, HttpError) and e.res.status == 0:
        return str(e.reason.reason) if hasattr(e.reason, "reason") else relay.NOT_CONNECTED_MSG
    return f"{prefix}: {e}"


class _Progress(Watcher):
    def __init__(self, loader_name: str = "Minecraft") -> None:
        self.total = 0
        self.loader_name = loader_name

    def handle(self, event) -> None:
        from portablemc.forge import ForgeInstallerDownloadEvent, ForgeProcessorProgressEvent
        if isinstance(event, ForgeInstallerDownloadEvent):
            _set(status=f"Getting the {self.loader_name} installer…", progress=None)
        elif isinstance(event, ForgeProcessorProgressEvent):
            _set(status=f"Setting up {self.loader_name} — step {event.index} of {event.total}",
                 progress=event.index / max(event.total, 1))
        elif isinstance(event, VersionLoadingEvent):
            _set(status=f"Preparing Minecraft {event.version}…")
        elif isinstance(event, DownloadStartEvent):
            self.total = event.entries_count
            relay.GAME_METER.begin(event.size)
            _set(status=f"Downloading {self.total} files through Firefox…", progress=0.0,
                 files={"done": 0, "total": self.total})
        elif isinstance(event, DownloadProgressEvent):
            if self.total and event.done:
                _set(progress=event.count / self.total, files={"done": event.count, "total": self.total})
        elif isinstance(event, DownloadCompleteEvent):
            _set(progress=None, files=None)


CURRENT_RUNNER = [None]   # the LogRunner of the game that's running, if any
_stop_game = [False]


def stop() -> None:
    """Play's Stop button: close a running Minecraft, or cancel the game's downloads.
    (The download queue has its own Stop; this one leaves it alone.)"""
    import subprocess
    r = CURRENT_RUNNER[0]
    proc = getattr(r, "process", None)
    if STATE.get("running") and proc is not None and proc.poll() is None:
        _stop_game[0] = True
        logbuf.add("helper", "Stop: closing Minecraft")
        proc.terminate()

        def make_sure():
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        threading.Thread(target=make_sure, daemon=True).start()
        return
    logbuf.add("helper", "Stop: cancelling the game's downloads")
    relay.RELAY.cancel("game")
    if STATE.get("busy"):
        _set(status="Stopping…")


def _stopped() -> None:
    _set(status="Stopped", error=None, progress=None, files=None)


def make_version(pack: dict, work_dir: Path):
    return loaders.make_version(pack, GAME_DIR, work_dir)


VALIDATE_REUSE_SECONDS = 600  # a sign-in checked this recently is trusted again
_validated_at: dict = {}


def play() -> None:
    with _lock:
        if STATE["busy"]:
            return
        STATE.update(busy=True, error=None, progress=None, status="Starting…", crash=None)
    relay.RELAY.reset_cancel("game")
    _stop_game[0] = False
    RUN(_play)


def _play() -> None:
    with relay.lane("game"):  # requests made for Play: Play's Stop cancels only these
        _play_in_lane()


def _play_in_lane() -> None:
    try:
        if not RELAY_CONNECTED():
            _set(error=relay.NOT_CONNECTED_MSG, status="")
            return
        email = _email()
        db = _db()
        sess = db.get(email, MicrosoftAuthSession) if email else None
        if sess is None:
            _set(error="Sign in first", status="")
            return
        sel = packs_api.selected(GAME_DIR, CONFIG_PATH)
        if sel is None:
            _set(error=packs_api.NO_PACK, status="")
            return
        _folder, pack, work_dir = sel
        _set(status="Checking sign-in…")
        if time.time() - _validated_at.get(email, 0) < VALIDATE_REUSE_SECONDS:
            pass  # checked a few minutes ago: skip the trip through Firefox
        elif not sess.validate():
            try:
                sess.refresh()
                db.save()
            except HttpError as e:
                if e.res.status == 0:
                    _set(error=_friendly(e, "Sign-in check failed"), status="")
                else:
                    _set(error="Sign-in expired — click Sign in again", status="")
                return
            except AuthError:
                _set(error="Sign-in expired — click Sign in again", status="")
                return
        _validated_at[email] = time.time()
        version = make_version(pack, work_dir)
        version.auth_session = sess
        settings = dict(packs_api.packs.DEFAULT_SETTINGS, **(pack.get("settings") or {}))
        if settings.get("width") and settings.get("height"):
            version.resolution = (int(settings["width"]), int(settings["height"]))
        install_started = time.time()
        relay.GAME_METER.begin(0)  # count only what this Play downloads
        env = version.install(watcher=_Progress(loaders.LOADER_NAMES.get(pack["loader"], "Minecraft")))
        import history
        history.record(f"game files for {pack['name']}", relay.GAME_METER.snapshot()["done"], time.time() - install_started)
        memory = settings.get("memory") or config.load_config(CONFIG_PATH).get("memory") or "4G"
        extra = split_jvm_args(settings.get("jvm_args") or "")
        # PortableMC puts the Java program first; options go right after it.
        relay_args = []
        if config.load_config(CONFIG_PATH).get("mojang_relay", True):
            import mcapi  # the game's own Mojang requests (servers, skins) go through Firefox too
            relay_args = mcapi.jvm_args(config.PORT)
            env.game_args = list(getattr(env, "game_args", [])) + mcapi.game_args(config.PORT)
        env.jvm_args[1:1] = [f"-Xmx{memory}"] + extra + relay_args
        _set(status=f"Minecraft is running ({pack['name']})", progress=None)
        launch_seq = logbuf.add("helper", f"Launching Minecraft {pack['mc_version']} ({pack['loader']}) for {pack['name']}")
        if relay.RELAY.cancelled("game"):
            _stopped()
            return
        if config.load_config(CONFIG_PATH).get("minimize_on_launch"):
            try:
                import winutil
                winutil.minimize_windows("MC Helper", "Firefox")
            except Exception:  # noqa: BLE001  never stop the game for this
                pass
        started = time.time()
        runner = LogRunner()
        CURRENT_RUNNER[0] = runner
        _set(running=True)
        try:
            env.run(runner)
        finally:
            CURRENT_RUNNER[0] = None
            _set(running=False)
            try:
                packs_api.packs.add_play_time(GAME_DIR, _folder, time.time() - started)
            except (OSError, ValueError, AttributeError):
                pass
        if _stop_game[0]:
            _set(status=f"Minecraft was closed with Stop ({pack['name']})")
            return
        _check_crash(work_dir, started - 1, runner.exit_code, launch_seq)
        if not STATE.get("crash"):
            _set(status=f"Minecraft closed ({pack['name']})")
    except DownloadError as e:
        if relay.RELAY.cancelled("game"):
            _stopped()
            return
        if not RELAY_CONNECTED():
            msg = relay.NOT_CONNECTED_MSG
        else:
            msg = f"{len(e.errors)} files failed to download through Firefox — click Play to try again"
        _set(error=msg, status="", progress=None)
    except Exception as e:  # show anything unexpected on the page
        if relay.RELAY.cancelled("game"):
            _stopped()
            return
        _set(error=_friendly(e, "Couldn't start Minecraft"), status="")
    finally:
        _set(busy=False)


# ---- page API -----------------------------------------------------------

def _state() -> dict:
    with _lock:
        s = dict(STATE)
    try:
        s["account"] = account()
    except Exception:
        s["account"] = None
    s["signing_in"] = LOGIN.pending is not None
    s["bytes"] = relay.GAME_METER.snapshot()
    return s


STATE_PROVIDERS.append(_state)
AUTH_CALLBACK.append(lambda q: LOGIN.complete(q, from_callback=True))


@api("POST", "/api/login")
def post_login(query, body):
    try:
        return 200, {"auth_url": LOGIN.start(str(body.get("email", "")))}
    except ValueError as e:
        return 400, {"error": str(e)}


@api("GET", "/api/accounts")
def get_accounts(query, body):
    return 200, {"accounts": accounts()}


@api("POST", "/api/accounts/use")
def post_accounts_use(query, body):
    try:
        return 200, use_account(str(body.get("email", "")))
    except ValueError as e:
        return 400, {"error": str(e)}


@api("POST", "/api/accounts/forget")
def post_accounts_forget(query, body):
    forget_account(str(body.get("email", "")))
    return 200, {"accounts": accounts()}


@api("POST", "/api/login/complete")
def post_login_complete(query, body):
    LOGIN.complete(str(body.get("pasted", "")))
    return 200, {"ok": True}


@api("GET", "/api/skin")
def get_skin(query, body):
    import skins
    try:
        return 200, skins.current()
    except ValueError as e:
        return 400, {"error": str(e)}


@api("POST", "/api/skin")
def post_skin(query, body):
    import base64
    import binascii
    import skins
    try:
        png = base64.b64decode(str(body.get("png_b64", "")), validate=True)
        skins.upload(png, str(body.get("variant", "classic")))
        logbuf.add("helper", "Skin changed")
        return 200, skins.current()
    except (ValueError, binascii.Error) as e:
        return 400, {"error": str(e)}


@api("POST", "/api/skin/reset")
def post_skin_reset(query, body):
    import skins
    try:
        skins.reset()
        logbuf.add("helper", "Skin reset to default")
        return 200, skins.current()
    except ValueError as e:
        return 400, {"error": str(e)}


@api("POST", "/api/cape")
def post_cape(query, body):
    import skins
    try:
        cape = body.get("id") or None
        skins.set_cape(cape)
        logbuf.add("helper", "Cape changed" if cape else "Cape hidden")
        return 200, skins.current()
    except ValueError as e:
        return 400, {"error": str(e)}


@api("GET", "/api/crash")
def get_crash(query, body):
    return 200, {"crash": STATE.get("crash"), "text": crash_report_text()}


@api("POST", "/api/stop")
def post_stop(query, body):
    stop()
    return 200, {"ok": True}


@api("POST", "/api/play")
def post_play(query, body):
    play()
    return 200, {"ok": True}


def _accounts_print():
    import changes
    return (_email(), changes.file_print(GAME_DIR / "portablemc_auth.json"))


def _watch():
    import changes
    changes.watch("accounts", _accounts_print)


_watch()
