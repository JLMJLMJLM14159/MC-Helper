MC HELPER - Minecraft 1.21.1 + Fabric through Firefox
=====================================================

Everything this program downloads (the game, Java, mods) and your Microsoft
sign-in goes through Firefox, so it uses your Firefox VPN extension.

ONE-TIME SETUP
--------------
1. Python (portable, no admin):
   In Firefox, go to https://www.python.org/downloads/windows/ and download
   "Windows embeddable package (64-bit)" for Python 3.12.
   Unzip it into the "python" folder here, so that python\python.exe exists.
   (If Python is already installed on this PC you can skip this.)

2. The Firefox extension:
   - Signed copy (stays installed): open the signed .xpi file in Firefox.
   - Or for now: go to about:debugging#/runtime/this-firefox,
     click "Load Temporary Add-on..." and pick extension\manifest.json
     (temporary add-ons disappear when Firefox restarts).

EVERY TIME
----------
1. Open Firefox with your VPN on.
2. Double-click start.bat and leave its black window open.
   The MC Helper page opens at http://localhost:7878
3. First time only: type your Microsoft account email and click Sign in.
   Sign in on the Microsoft tab that opens. If the page doesn't update by
   itself, copy the address of the page you end up on and paste it into the
   box on the MC Helper page.
4. Click Play. The first time it downloads about 1 GB through Firefox, so it
   takes a while. Keep Firefox open until the game starts.

MODPACKS
--------
Each modpack has its own Minecraft version, loader (Fabric, NeoForge or Forge),
mods, settings and worlds. Click "Choose modpack..." (left side) to:
- select one of your modpacks (each has Rename, Duplicate and Delete),
- "+ Create new modpack" (name, Minecraft version, loader),
- "Browse modpacks" on Modrinth,
- "Import .mrpack / CurseForge zip" - this always makes a NEW modpack from the
  file (any size); it never adds to the one you have selected. CurseForge
  files are downloaded from the CurseForge website through Firefox; if its
  bot check turns your VPN away, MC Helper gets the file names from CFWidget
  (api.cfwidget.com, a public CurseForge file list) and downloads straight
  from CurseForge's file servers (needs extension 0.9.0).
The list shows each pack's icon and when you last played it; sort it by
last played, name or newest.
- Fabric: Minecraft 1.14 and newer. NeoForge: 1.20.1 and newer.
  Forge: 1.12.2 and newer.
- Files: game\packs\<pack>\ (mods, config, saves, options.txt, pack.json).
  The game itself, libraries and Java are shared in game\ and downloaded once.
- Duplicate copies the mods and config (not worlds). Delete moves the pack to
  game\deleted-packs\ - nothing is erased, worlds included.
- Your old 1.21.1 setup was moved into the pack "1.21.1 Fabric".

MODS, RESOURCE PACKS, SHADERS, DATA PACKS
-----------------------------------------
Tabs under the Play button. Each shows what's installed in the selected
modpack and lets you browse Modrinth: leave the search box empty to see the
most popular, pick a sort, and use the page numbers to see everything.
- Mods go in mods\ (required dependencies are added automatically - also
  when an update needs a mod it didn't need before; mods you turned off
  stay off). Mods from CurseForge links don't list what they need: check
  the mod's page.
- Resource packs go in resourcepacks\, shaders in shaderpacks\.
  Shaders need Iris (Fabric/NeoForge) or Oculus (Forge); the Shaders tab
  offers to install it.
- Data packs go into one world at a time (every kind of modpack):
  * "Add to a world...": pick the world; it goes in that world's datapacks
    folder. Add it to more worlds the same way.
  * "Use in a new world": saved in new-world-datapacks\. Click "Show files",
    then in Minecraft: Create World -> More -> Data Packs, and drag the files
    onto that screen. Best for terrain packs (like Terralith).
  Data packs an older MC Helper put in config\paxi\datapacks\ (loaded into
  every world by the Paxi mod) are still listed so you can remove them.
- A progress bar shows downloads (counted in files, not megabytes).

VANILLA MODPACKS
----------------
"+ New" -> Vanilla: plain Minecraft, any release. No mods, but:
- Resource packs work as usual.
- Shaders: only "vanilla shaders" (built from resource packs, Minecraft 1.17+).
  They go in resourcepacks\ - turn them on in Options -> Resource Packs.
  Shader packs like BSL or Complementary need Iris, which is a mod.
- Data packs (Minecraft 1.13+), two choices:
  * "Use in a new world": saved in new-world-datapacks\. Click "Show files",
    then in Minecraft: Create World -> More -> Data Packs, and drag the files
    onto that screen. Use this for terrain packs (like Terralith) so the whole
    world is generated with them.
  * "Add to a world...": puts it straight into an existing world. Terrain packs
    only change chunks you haven't explored yet.

BROWSE MODPACKS
---------------
"Choose modpack..." -> "Browse modpacks" searches Modrinth modpacks (Fabric,
NeoForge, Forge). Installing one creates a new modpack with everything in it.

Like the Modrinth App, what came with the modpack is shown in its own locked
section ("From the modpack"): you can turn those mods off, but not remove or
change them. Anything you install afterwards appears under "Added by you".
- Update modpack: switch to another version of the modpack. Your added mods,
  worlds and config files you changed are kept. (If the new version uses a
  different Minecraft version, run Update all for your added mods.)
- Unlink: turns everything into normal content you can change freely; the
  modpack can't be updated after that.

DETAILS PAGES
-------------
Click any mod, pack or modpack's name to see its full Modrinth page:
description, every version (filter by loader, Minecraft version, release or
beta; click a version for its changelog), pictures, what it needs, and for
modpacks the mods inside. "Install this version" installs exactly that one;
"Pin" keeps it there when you click Update all.
- Versions tab: "Install this version" on every version (for a modpack it makes
  a new modpack with that version). A mod version that doesn't fit your pack's
  Minecraft version or loader is greyed out and says why.

MANAGING A MODPACK (the Pack tab)
---------------------------------
- Play time and last played, icon, notes.
- Settings: memory, extra Java options, window size.
- Worlds: back up (zips in game\backups), restore (as a copy - never
  overwrites), delete (moved to game\deleted-worlds).
- Screenshots, and the multiplayer server list (close Minecraft first).
- Export .mrpack... (saved in the exports folder) to share or upload to
  Modrinth. Like the Modrinth app, it shows the modpack's folder: tick the
  files and folders to include (open a folder to pick only some of it, e.g.
  one world from saves), and set the name, version and summary. Mods,
  config, resource packs and shaders are ticked to start with; your choice is
  remembered for next time. (Import .mrpack is in "Choose modpack...".)

MODS
----
- The Mods tab lists everything in the modpack as five separate lists: mods
  from the modpack (click to open), mods added by you, resource packs,
  shaders and data packs (with the world each one is in). Each has its own
  Update and Remove buttons; "Add ..." jumps to that tab to browse for more.
  The other tabs list only their own kind.
- "Add a file..." (next to Update all): pick a file on your PC and MC Helper
  looks inside to see what it is, then copies it into mods, resourcepacks,
  shaderpacks or new-world-datapacks. It says no (and why) if it's none of
  those, or if it's a mod for a different loader (e.g. a Forge mod in a
  Fabric pack). Modpacks go through "Import .mrpack / CurseForge zip".
- "Turn off" a mod without deleting it (it's renamed to .jar.disabled).
- Each mod, resource pack, shader or data pack with a newer version has its
  own "Update" button (hover it to see the new version); Update all does them
  all at once. Updating one by hand works even if it's pinned.
- Tick the boxes next to several items to turn them off/on, update just those,
  or remove them together ("Select all" ticks everything).
- Mod sets (Mods tab, next to Update all): "Save as set..." remembers which
  mods are on and off right now (e.g. "Performance", "Shaders"); pick a set
  from the menu to switch. Mods added later stay on.
- Tabs show how many updates are waiting (e.g. "Mods 3").
- Names, icons, versions and "from the modpack / added by you" show at once:
  MC Helper remembers what Modrinth said about each file (game\mod-info.json)
  and keeps icons in game\icon-cache. Only the update check asks Modrinth
  each time ("Checking for updates..." until it's done).
- Search has a category menu (Optimization, Adventure, 16x ...).
- Modrinth links: paste a link (https://modrinth.com/mod/sodium, a modpack,
  resource pack, shader or data pack) into the box under the search, or
  straight into the search box, and it shows that project with its Install
  button and whether it fits your modpack. A link to one version
  (.../version/0.6.0) also offers "Install 0.6.0". Either box takes a
  CurseForge link too.
- CurseForge: Settings -> "Search on: CurseForge". Searching then opens
  CurseForge's own search in a new tab (filtered to your modpack's version and
  loader). Copy the address of what you want, paste it under "Browse
  CurseForge" and click Look up: MC Helper picks the right file for your pack
  (via CFWidget) and Install downloads it from CurseForge's file servers.
  Works for mods, resource packs, shaders, data packs and modpacks. CurseForge
  doesn't say which other mods a mod needs - check its page.
- If Minecraft crashes, the left column shows what the crash report says and
  which mod it names, with a button to turn that mod off.

ACCOUNT, SKIN AND CAPE
----------------------
The Account card (top left; click it) opens a screen showing who's signed in, the
other accounts on this computer (switch / sign in again / remove / add
another, all right there), and:
- A 3D preview of your skin: drag to turn it, scroll to zoom. "Show cape"
  and "Walk" switch the cape and a walking animation on and off. Hover a cape
  in the Cape tab to try it on. If WebGL is switched off in Firefox (common on
  school/work computers), a simpler 3D view drawn without WebGL is used instead.
- Skin: upload a new 64x64 PNG (classic or slim arms) or reset to the default.
- Cape: a preview of every cape your account owns; click one to wear it, or
  "No cape".
Skins and capes change your account everywhere (every modpack, other
launchers, servers). Java Edition only.

SLOW DOWNLOADS
--------------
- The page keeps itself up to date: every second it asks MC Helper what has
  happened (a numbered list: a mod landed on disk, a pack appeared, an icon was
  saved, the queue moved, an account changed, a world was added) and reloads
  just those parts. MC Helper also looks at the modpack's folders about once a
  second, so files you add or delete yourself in Explorer show up too. The
  installed list updates from disk straight away while downloads run; the full
  check with Modrinth (names, updates) follows once they've finished.
- Progress shows "x / y MB" for every kind of download, on Modrinth and
  CurseForge alike (mods, packs, shaders, data packs, modpacks, modpack updates,
  CurseForge links). Files already saved from an earlier, paused try count as
  done, so the bar ends full.
- Play and downloads are separate: the Downloads card (under Play) has its own
  Stop / Resume, so you can play while mods download, and stopping one never
  stops the other.
- Queue: everything you install lines up in one queue. The first one downloads
  and stays in the queue until it has completely finished. Stop pauses it (it
  stays first; Resume carries on). The queue screen has the same Pause /
  Resume button at the top. Stop also tells Firefox to drop the files
  it was downloading, so the internet is free straight away; the button says
  "Stopping..." for the moment the current step needs to wind down (also with
  Direct connection on a very slow line). A job that
  managed to finish anyway counts as done, not paused. "Do now" moves another one in front: the
  running one pauses, keeps what it already downloaded (shown as a small bar),
  and carries on afterwards. You can also move jobs up/down or remove them.
  Failed downloads are listed in the queue with "Retry" (also next to the
  error message), and are remembered across restarts.
- A modpack install (or modpack update) that stops part-way keeps what it
  already downloaded; installing again only fetches the rest.
- The queue is saved to disk after every change (game\queue.json), so updating
  MC Helper, closing it or a crash doesn't lose it: it comes back when MC Helper
  starts. A paused queue stays paused; one that was downloading carries on by
  itself once Firefox (or Direct connection) is ready.
- Parallel downloads (left column, under Settings): how many files download at
  once through Firefox (default 16, up to 32). More can be faster when your VPN
  slows each connection down.
- Download elsewhere: "Game files elsewhere..." under Play (Minecraft, the
  loader, libraries and Java for the selected modpack - not mods), and "Elsewhere..." next
  to every Install button (a mod with the mods it needs, a resource pack,
  shader, data pack or modpack). It works even while something else is
  downloading. MC Helper makes a list of every file it still needs
  (mc-download.txt). On a computer/network
  without the slowdown, put the list in a folder and run:
      curl.exe --parallel --parallel-max 8 --create-dirs --fail --retry 3 -K mc-download.txt
  (Windows 10/11 already has curl; on Mac/Linux use "curl".) Copy the "files"
  folder it makes (or a .zip of it) into MC Helper's "inbox" folder and click
  "Add files from inbox". Then click Play / Install as usual: files you brought
  back are used instead of downloading. Forge/NeoForge may need a second, small
  list after the first one.

LOG
---
The Log tab shows what MC Helper is doing (downloads, sign-in, errors, the
extension connecting) and Minecraft's own output while it runs. Use the
Game / Helper buttons to filter, and Copy to paste it into a message when
something goes wrong. It's also saved in logs\mc-helper.log.
At the top: how much was downloaded through Firefox today / this week /
this month; each download also logs its size and speed.

ACCESS KEYS (only people you choose can use your copy)
------------------------------------------------------
Off until you set it up. Do this on YOUR PC, in YOUR MC Helper folder:
1. Double-click owner-tools.bat and choose 1 (Set up). This makes a secret
   in your user folder (C:\Users\<you>\.mc-helper-owner) and locks this
   copy to it. Back that folder up - without it you can't make new keys.
   Your own PC is always unlocked.
2. Choose 3 (Make a zip to share) and give people mc-helper-share.zip. It
   leaves out your worlds, mods, settings and sign-in.
3. When they start it and sign in, it shows a line like
   "Steve 069a79f444e94726a5befca90e38aaf5". They send it to you.
4. Double-click owner-tools.bat, choose 2, paste their line, and send them
   the key it prints (optionally make it run out after some days). They
   paste it into MC Helper once. Every key you make is also saved in
   issued-keys.txt in that secret folder; choose 4 to list them with their
   expiry dates (a key with an expiry stops working after that date).
A key only works for that one Minecraft account, so passing it on to a
friend doesn't work. You can't take a key back once sent - if you need to,
run "owner-tools.bat setup --replace" and share a new zip; every old key
stops working.
owner-tools.bat only runs while MC Helper is signed in with the owner's account.
Limits: this stops casual sharing, not someone who edits the Python code.
MC Helper includes PortableMC (GPL licence), so the people you give it to
are legally allowed to change it and pass it on.
Updating: when you unzip a new version over your folder, your lock
(app\owner.pub) is kept, because the new zip doesn't contain one.

GOOD TO KNOW
------------
- Singleplayer works. In-game skins, capes, chat keys and the server sign-in
  check go through Firefox (Settings: "In-game Mojang through Firefox",
  extension 0.8.0 or newer), for Minecraft 1.16 and newer. The Log tab says
  "Game: signing in to servers goes through Firefox" when it's working. (Older
  versions have Mojang's addresses built in: only their skins go through
  Firefox.) The connection to a server itself doesn't, so multiplayer only
  works if your normal connection can reach that server.
- Settings: "Minimise Firefox when the game starts".
- Settings: "Direct connection" makes MC Helper download and sign in by itself,
  straight out like a normal launcher - no Firefox, no extension, no VPN. Use
  it on a network that isn't blocked, or if you don't have the extension. It
  stays on until you turn it off (a note at the top reminds you).
- Pack tab -> "Use performance options" fills tuned Java options (can smooth
  out stutter; doesn't make start-up faster).
- Keyboard: Esc = Back, / = search box.
- Updating MC Helper: Settings -> "Check for updates" asks GitHub for the
  newest version and "Update now" copies it in and restarts (your modpacks,
  worlds, settings, sign-in and access-key lock stay). The repository is
  public, so no GitHub token is needed (a token saved by an older version is
  deleted from config.json). "or from a zip..." still works with a
  mc-helper.zip. The Firefox extension is updated separately.
- Your sign-in is good for a while; if it says "Sign-in expired", sign in again.
- "Switch account / sign in again" (top left) lists every account you've signed
  in with: pick one and MC Helper refreshes its sign-in through Firefox (no
  password page unless Microsoft asks again - then the email is filled in).
  "Use a different email..." adds another account; Remove forgets one.
- Memory: edit config.json (created after first sign-in), e.g. "memory": "6G".
- Everything lives in this folder. Delete the folder to remove it all.
- Uses PortableMC 4.4.1 (GPL-3.0, app\portablemc\LICENSE) for sign-in and launching.
- The page uses marked (MIT) and DOMPurify (Apache-2.0/MPL-2.0) to show Modrinth
  descriptions safely, and skinview3d (MIT, with three.js, MIT) for the 3D skin;
  licences in app\web\vendor.
  This copy is modified: changes in app\portablemc\forge.py are marked
  "mc-helper patch" (newer Forge/NeoForge installers; Mojang mappings
  downloaded through Firefox).
