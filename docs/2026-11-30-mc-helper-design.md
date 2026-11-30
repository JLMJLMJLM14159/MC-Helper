# MC Helper — design

Date: 2026-11-30 · Status: draft for approval (test results folded in)

## Intent

The user plays Minecraft Java on a Windows PC whose network blocks Microsoft/Xbox sign-in
**and** Mojang's download servers. The only way out is the **Browsec VPN extension in
Firefox**, which only carries Firefox's own traffic. The user can't install a VPN app (no
admin), but can run portable programs (Node.js already ran).

They want the *simplest possible* way to play modded Minecraft: one screen, no menus, mods
from Modrinth with one-click install and update. Simplicity beats features.

## Goals

1. Sign in with the user's own Microsoft account (legitimately; no offline/cracked mode).
2. Download and launch one Minecraft version with Fabric, all downloads going through Firefox.
3. Search Modrinth, install a mod (with its required dependencies), remove a mod, and
   "Update all" — for that one profile.
4. Portable: lives in one folder, no admin rights, nothing installed system-wide.

## Non-goals

- Multiplayer through the VPN. The running game connects directly; online servers only work
  if the normal network allows them. Singleplayer must work.
- Multiple profiles/instances, Forge/Quilt/NeoForge, CurseForge, modpacks, resource-pack
  management, skin changing.
- Browsers other than Firefox.

## Anti-goals (a failure even if it "works")

- Installing a custom root certificate or anything needing admin rights.
- Extracting or reusing Browsec's proxy servers or credentials.
- Using another launcher's app ID from our own sign-in code. (Running PortableMC's own
  sign-in code, which carries its own app ID, is fine — see Approaches.)
- Storing the user's password. Offline/"cracked" accounts.
- Menus and settings creep. If a feature needs a settings page, it's probably out of scope.

## Constraints

- Firefox + Browsec extension is the only route out. Anything non-Firefox is blocked.
- `meta.prismlauncher.org` is reachable without VPN (irrelevant now; noted for completeness).
- Modrinth API is reachable from a Firefox page and allows cross-site requests (verified: HTTP 200 in test).
- Windows 10/11, no admin. Python is not installed; Node.js is.
- Browser pages can't read responses from Microsoft/Xbox/Mojang hosts (no CORS), so a
  **Firefox extension of our own** is required.

## Approaches considered

1. **Own full launcher** (download + launch logic written from scratch). Most control, most
   code, and a new Microsoft app ID needing Mojang approval with unknown wait. Rejected.
2. **Prism Launcher + helper** (helper pre-fills Prism's files and `accounts.json`). Depends
   on Prism's internal formats; Prism's own refresh/downloads fail and show errors; still
   needs our own approved app ID. Rejected. Variant routing Prism through a local proxy
   needs a custom root certificate — anti-goal.
3. **PortableMC 4.4.1 wrapped so its network goes through Firefox** — **chosen.**
   PortableMC is a pure-Python, menu-less launcher (GPL-3.0). Its own approved Microsoft app
   ID does the sign-in, so no Mojang approval wait. All its network traffic goes through two
   places (verified in the 4.4.1 source):
   - `portablemc/http.py: http_request()` — every API/JSON call (auth, manifests, Fabric meta,
     Java runtime meta). Other modules do `from .http import http_request`, so the
     replacement must be installed **before** `auth`, `standard`, `fabric` are imported.
   - `portablemc/download.py` — multi-threaded file downloader using `HTTPSConnection`
     (game jar, libraries, assets, Java runtime). `DownloadEntry` has `url, size, sha1, dst,
     name, executable`.
   PortableMC 5.x is compiled Rust and can't be rerouted without a certificate, so 4.4.1 is
   pinned.

## The design

### Pieces (one portable folder)

```
mc-helper/
  start.bat            → runs the local server with the bundled Python, opens Firefox page
  python/              → Windows "embeddable" Python 3.x zip, unpacked (no installer, no admin)
  app/
    server.py          → local server (Python stdlib only)
    relay.py           → replacements for PortableMC's http_request and downloader
    portablemc/        → vendored PortableMC 4.4.1, unmodified
    web/index.html     → the one screen
  extension/           → Firefox extension (temporary add-on)
  game/                → PortableMC main dir: versions, libraries, assets, jvm, mods, saves
```

My call: the local program is **Python, not Node**, so there's one runtime (PortableMC needs
Python anyway). The throwaway test stays Node.

### How a request travels (Path A — decided by test)

Test result (2026-11-30): both paths go through Browsec, but Path B got HTTP 414 from Xbox Live
(the `?__xh=` marker in the URL is rejected); Path A got the expected clean 401 from Xbox and
Minecraft. **Path A is used: the extension's background script makes every request.**

```
PortableMC (python) → relay.py → server.py job queue
   ← extension background script long-polls server.py for jobs
   → background fetch() through Firefox (Browsec)
   → background POSTs the response (status, headers, raw body) back to server.py
   → relay.py returns it to PortableMC
```

- The page is only the screen; relay traffic never passes through it. The extension works
  whenever Firefox is open, even if the page's tab is closed.
- The background runs several fetch workers in parallel (start with 6) so asset downloads
  (thousands of small files) aren't serial.
- Binary bodies travel background→server as raw POST bodies (not base64/JSON).
- `relay.py`'s downloader keeps PortableMC's contract: write to `dst`, check `size`/`sha1`,
  set executable bit as needed, report progress/errors the way PortableMC's events expect.
- The extension needs host permissions for every host it fetches (at least):
  `login.live.com`, `user.auth.xboxlive.com`, `xsts.auth.xboxlive.com`,
  `api.minecraftservices.com`, `piston-meta.mojang.com`, `piston-data.mojang.com`,
  `launchermeta.mojang.com`, `launcher.mojang.com`, `libraries.minecraft.net`,
  `resources.download.minecraft.net`, `meta.fabricmc.net`, `maven.fabricmc.net`,
  `api.modrinth.com`, `cdn.modrinth.com`, and `http://localhost/*`. The builder logs any other
  host PortableMC hits and adds it.
- **Firefox ignores ports in match patterns** (found the hard way: `http://localhost:7878/*`
  matched nothing). Use `http://localhost/*` and check the port in code.
- Only accept jobs from our own server (fixed port); the extension must not act as an open
  relay for other local pages.
- Path B (header unlocking) code is dropped.

### Sign-in

PortableMC's sign-in: opens `login.live.com` (its app ID, redirect to
`https://www.theorozier.fr/portablemc/auth`), and that page hands the result back to a
temporary server PortableMC runs on `127.0.0.1:<port>`. In our setup:
- The login page and the redirect page load in a normal Firefox tab → through the VPN.
- `webbrowser.open` must open **Firefox** specifically; the wrapper replaces it to ask our
  page to open the URL in a new tab (don't rely on Windows' default browser).
- The token exchange and Xbox/Minecraft calls go through `http_request` → relayed.
- Tokens are stored by PortableMC in `game/` (its auth database); refreshes are relayed too.
- The user enters their email once (PortableMC needs it as the login hint / account key).

### The one screen

```
 Minecraft 1.21.1  Fabric            Signed in: YourName  [Sign in again]
 ─────────────────────────────────────────────────────────────
 Mods        [search Modrinth…            ]  [Update all]
   Sodium            0.6.x   ✓ up to date        [remove]
   Iris              1.8.x   ⬆ update available  [remove]
 ─────────────────────────────────────────────────────────────
                         [ ▶ PLAY ]        progress / status line
```

- Version: **fixed at 1.21.1** (user's decision), shown as a label, not a dropdown. Kept in
  one constant/config value so changing it later is a one-line edit plus a test launch.
- Mods: Modrinth search filtered to Fabric + the chosen version. Install resolves required
  dependencies (and Fabric API when a mod needs it). "Update all" uses Modrinth's
  hash-based update lookup (`POST /v2/version_files/update`, sha1 of local jars), so no
  separate database of installed mods is needed. Mod names/icons come from Modrinth by hash.
- Mod jars dropped in by hand still show (as "unknown" if Modrinth doesn't recognise them).
- Play: makes sure version + Fabric + Java are downloaded (via relay), then launches through
  PortableMC with the signed-in account. Status line shows progress and errors in plain words.
- If the extension isn't loaded, the page says so prominently with how to load it.

### Settings decided (no UI for them)

- Memory: a sensible default (e.g. 4 GB), editable in a small config file only.
- Game folder: `mc-helper/game/`.

## Known risks

1. ~~Extension bridge~~ — fixed (cause: port in match pattern). Test passes.
2. ~~Path through Browsec~~ — resolved: Path A goes through Browsec and reaches all hosts.
3. **PortableMC 4.4.1 age:** may not understand the newest Minecraft versions' metadata.
   Only 1.21.1 is supported; verify with a real launch. If it fails, fix narrowly in the
   vendored copy and tell the user.
4. **PortableMC's app approval:** assumed valid because its users sign in; first real sign-in
   confirms it.
5. **Firefox exposure:** long downloads need the Firefox tab open; closing it pauses work.
6. **Python embeddable distribution** has a `._pth` file controlling import paths; must
   include `app/`. Getting Python onto the PC: python.org may or may not be reachable
   without VPN — if not, it's downloaded once through Firefox normally.

## Left to the builder

Relay protocol details (endpoints, job IDs, timeouts, retries), page styling, how progress is
shown, server port, how the wrapper starts PortableMC (CLI entry vs library calls), Modrinth
request details, error wording.

## Distribution of the extension

During development it's loaded as a temporary add-on. Once stable, the user signs it on
addons.mozilla.org as an unlisted ("On your own") add-on so it stays installed. No source
submission needed (plain, unminified files). Each change = version bump + re-sign. The
manifest must include `browser_specific_settings.gecko.data_collection_permissions:
{"required": ["none"]}` or AMO validation fails.
