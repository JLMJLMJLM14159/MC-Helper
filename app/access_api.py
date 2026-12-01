"""Access-key routes, the /api/state entry and the lock on every other page action."""
import config
import access
import game
from server import ACCESS_GATE, STATE_PROVIDERS, api

CONFIG_PATH = config.CONFIG_FILE


def _account():
    try:
        return game.account()
    except Exception:
        return None


def current(key=None) -> dict:
    if key is None:
        key = config.load_config(CONFIG_PATH).get("access_key")
    return access.status(_account(), key, access.load_pub())


def _gate():
    s = current()
    return None if s["unlocked"] else s.get("reason") or "This copy of MC Helper is locked."


@api("POST", "/api/access/key")
def post_key(query, body):
    key = access.clean_key(body.get("key", ""))
    s = current(key)
    if not s["unlocked"]:
        return 400, {"error": s.get("reason") or "That access key doesn't work."}
    cfg = config.load_config(CONFIG_PATH)
    cfg["access_key"] = key
    config.save_config(cfg, CONFIG_PATH)
    return 200, {"ok": True}


STATE_PROVIDERS.append(lambda: {"access": current()})
ACCESS_GATE.append(_gate)
