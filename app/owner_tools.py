"""Owner tools for access keys. Run with owner-tools.bat (or python app/owner_tools.py).

  setup                 make your secret and lock this copy to it (once)
  key <ID> [name] [--days N]
                        make an access key for one Minecraft account ID
  share                 zip this copy (without your worlds/settings) to give to people
  list                  the keys you've made, with names and expiry dates
  (nothing)             ask what to do
"""
import datetime
import os
import sys
import zipfile
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import access  # noqa: E402
import config  # noqa: E402
import ed25519  # noqa: E402

# Only the owner may use these tools: MC Helper must be signed in with this Minecraft account
# and this Microsoft email. (The email is kept as a SHA-256 fingerprint, not in plain text.)
OWNER_NAME = "JLMJLMJLM7585"
OWNER_EMAIL_SHA256 = "8fa07dded8a23e5e8daa04cf140dc4d1a66fba432e924ce533a6784596101e8c"

SHARE_PARTS = ["start.bat", "README.txt", "app", "extension", "python"]
SHARE_SKIP_NAMES = {"__pycache__", "owner_tools.py"}


def setup(replace: bool = False) -> str:
    folder = access.owner_dir()
    pub = access.load_pub()
    secret = access.load_secret(folder)
    if secret is not None and pub == ed25519.public_key(secret):
        return f"Already set up. Your secret is in {folder / access.SECRET_NAME}"
    if pub is not None and not replace:
        raise SystemExit("This copy is already locked to someone else's secret, which isn't on this PC.\n"
                         "If it's yours and you lost the secret, run: owner-tools.bat setup --replace\n"
                         "(every key you made before will stop working).")
    if secret is None:
        folder.mkdir(parents=True, exist_ok=True)
        secret = os.urandom(32)
        (folder / access.SECRET_NAME).write_text(secret.hex(), encoding="ascii")
    access.PUB_FILE.write_text(ed25519.public_key(secret).hex() + "\n", encoding="ascii")
    return (f"Done. This copy is now locked; only your PC and people with a key can use it.\n"
            f"Your secret is in {folder / access.SECRET_NAME}\n"
            f"Keep it private and back it up: without it you can't make keys for this copy.")


def parse_request(text: str):
    """'Steve 069a79f4...' (as the helper shows it) -> (uuid, name)."""
    uuid = None
    rest = []
    for word in str(text).split():
        if uuid is None and access.norm_uuid(word):
            uuid = access.norm_uuid(word)
        else:
            rest.append(word)
    return uuid, " ".join(rest)


def make(request: str, name: str = "", days: int = 0) -> str:
    secret = access.load_secret()
    pub = access.load_pub()
    if secret is None or pub != ed25519.public_key(secret):
        raise SystemExit("Run setup first (owner-tools.bat setup).")
    uuid, req_name = parse_request(request)
    if not uuid:
        raise SystemExit("That isn't a Minecraft account ID. Ask them for the line MC Helper shows on its lock screen.")
    name = name or req_name
    expires = datetime.date.today() + datetime.timedelta(days=days) if days > 0 else None
    key = access.make_key(secret, uuid, name, expires)
    with open(access.owner_dir() / "issued-keys.txt", "a", encoding="utf-8") as f:
        f.write(f"{datetime.date.today()}  {name or '?'}  {uuid}  expires={expires or 'never'}\n{key}\n\n")
    return key


def issued() -> list:
    """Keys made so far: [{date, name, uuid, expires, expired}] (from issued-keys.txt)."""
    try:
        text = (access.owner_dir() / "issued-keys.txt").read_text(encoding="utf-8")
    except OSError:
        return []
    today = datetime.date.today().isoformat()
    out = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[-1].startswith("expires=") and access.norm_uuid(parts[-2]):
            exp = parts[-1][len("expires="):]
            out.append({"date": parts[0], "name": " ".join(parts[1:-2]), "uuid": parts[-2],
                        "expires": exp, "expired": exp != "never" and exp < today})
    return out


def list_text() -> str:
    keys = issued()
    if not keys:
        return "You haven't made any keys yet."
    rows = [f"{'Made':<11} {'Name':<17} {'Expires':<11} Account ID"]
    for k in keys:
        exp = k["expires"] + (" (ran out)" if k["expired"] else "")
        rows.append(f"{k['date']:<11} {k['name'][:16]:<17} {exp:<11} {k['uuid']}")
    return "\n".join(rows)


def share(out: Path = None) -> Path:
    if access.load_pub() is None:
        raise SystemExit("Run setup first, so the copy you share is locked.")
    out = out or config.ROOT / "mc-helper-share.zip"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for part in SHARE_PARTS:
            src = config.ROOT / part
            files = [src] if src.is_file() else sorted(p for p in src.rglob("*") if p.is_file()) if src.is_dir() else []
            for f in files:
                rel = f.relative_to(config.ROOT)
                if SHARE_SKIP_NAMES.intersection(rel.parts):
                    continue
                z.write(f, Path("mc-helper") / rel)
    return out


def owner_problem():
    """None if MC Helper is signed in as the owner; otherwise why these tools won't run."""
    import hashlib
    from portablemc.auth import AuthDatabase, MicrosoftAuthSession
    email = (config.load_config().get("email") or "").strip()
    if not email:
        return "Owner tools only work for the owner. Start MC Helper (start.bat) and sign in with the owner's account first."
    db = AuthDatabase(config.GAME_DIR / "portablemc_auth.json")
    db.load()
    sess = db.get(email, MicrosoftAuthSession)
    name = getattr(sess, "username", "") or ""
    if (hashlib.sha256(email.lower().encode("utf-8")).hexdigest() != OWNER_EMAIL_SHA256
            or name.lower() != OWNER_NAME.lower()):
        return f"Owner tools only work for the owner's account. MC Helper is signed in as {name or email}."
    return None


def main(argv) -> None:
    problem = owner_problem()
    if problem:
        raise SystemExit(problem)
    args = list(argv)
    if not args:
        print("1) Set up (first time)\n2) Make an access key\n3) Make a zip to share\n4) List the keys I've made")
        choice = input("Choose 1, 2, 3 or 4: ").strip()
        if choice == "1":
            args = ["setup"]
        elif choice == "2":
            args = ["key", input("Paste the line they sent you (name and ID): ")]
            days = input("Days until it runs out (Enter = never): ").strip()
            if days:
                args += ["--days", days]
        elif choice == "3":
            args = ["share"]
        elif choice == "4":
            args = ["list"]
        else:
            return
    cmd = args.pop(0)
    if cmd == "setup":
        print(setup(replace="--replace" in args))
    elif cmd == "key":
        days = 0
        if "--days" in args:
            i = args.index("--days")
            days = int(args[i + 1])
            del args[i:i + 2]
        key = make(" ".join(args), days=days)
        print("\nSend them this key (it only works for their account):\n")
        print(key)
        print(f"\n(Also saved in {access.owner_dir() / 'issued-keys.txt'})")
    elif cmd == "list":
        print(list_text())
    elif cmd == "share":
        print(f"Made {share()} — give this zip to people, then send each of them a key.")
    else:
        print(__doc__)


if __name__ == "__main__":
    main(sys.argv[1:])
