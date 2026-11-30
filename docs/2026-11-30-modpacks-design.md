# MC Helper — modpacks across versions (design)

Date: 2026-11-30 · Status: draft for approval · Builds on `2026-11-30-mc-helper-design.md`

## Intent

The user builds modpacks on different Minecraft versions. Today the helper plays one
fixed profile (1.21.1 + Fabric). They want named modpacks, each with its own version and
loader, that they can create, save and switch between, stored inside PortableMC's
folder layout. Still one simple screen.

## Goals

1. Modpacks: create (name + Minecraft version + loader), select, rename, duplicate, delete.
2. Loaders: **Fabric, NeoForge, Forge** (user's choice). Forge must be tested.
3. Any Minecraft **release** version, including the new year-numbered ones (26.x),
   limited to what the chosen loader supports: Fabric ≥ 1.14; NeoForge ≥ 1.20.1;
   **Forge ≥ 1.12.2** (my call: older Forge needs extra legacy installers and, for
   1.6–1.7.10, downloads libraries at game start with Java's own networking, which
   would bypass Firefox).
4. Mods (search/install/update/remove) work on the selected pack, filtered by its version
   and loader on Modrinth.
5. Existing 1.21.1 Fabric setup (mods, worlds, options) is kept as the first pack.

## Non-goals

- Exporting/importing packs as files (`.mrpack`), CurseForge, Quilt, vanilla-only packs,
  snapshots — not asked for; easy to add later.
- Running two packs at once.
- Changing a pack's Minecraft version or loader after creation (duplicate it instead —
  mods are version-specific, so "change version" would silently break the pack).

## Anti-goals

- Losing worlds: delete never erases; it moves the pack to `game/deleted-packs/`.
- Re-downloading the game per pack.
- Menus creep: pack management is one row above the mods list.

## Storage (PortableMC's own split)

```
game/                       PortableMC main dir, shared by all packs
  versions/ libraries/ assets/ jvm/
  packs/<folder>/           PortableMC work dir for one pack
    pack.json               {"name", "mc_version", "loader", "loader_version", "created"}
    mods/ config/ saves/ options.txt ...
  deleted-packs/<folder>-<timestamp>/
config.json                 adds "pack": "<folder>" (selected pack)
```

- Folder name: made from the pack name (letters, digits, `-`, `_`; unique suffix if taken).
  Rename changes only `pack.json`'s name (folder stays — files may be in use).
- `loader_version` is resolved once at creation (latest stable for that MC version) and
  pinned, so a pack doesn't change under the user.
- Migration on first start: if `game/mods`, `game/saves`, `game/config` or
  `game/options.txt` exist and `game/packs/` doesn't, move them into
  `game/packs/1.21.1-fabric/` with a `pack.json` (name "1.21.1 Fabric"), and select it.
- Duplicate copies `mods/` and `config/` (not worlds) into a new pack with the same
  version/loader.

## Launch

`Context(main_dir=game, work_dir=game/packs/<folder>)`, then by loader:
- Fabric: `FabricVersion.with_fabric(mc, loader_version)`
- NeoForge: PortableMC `_NeoForgeVersion(<neoforge version>)`
- Forge: `ForgeVersion("<mc>-<forge version>")`

### PortableMC fixes needed (found by testing installs through the relay)

1. Newer (Neo)Forge installers need processor variables PortableMC 4.4.1 doesn't set:
   `ROOT`, `LIBRARY_DIR`, `MINECRAFT_VERSION`, `INSTALLER` (installer jar written to disk).
   Without them: `KeyError: 'ROOT'`.
2. The `DOWNLOAD_MOJMAPS` install step downloads Mojang mappings with Java's own
   networking — that would bypass Firefox and fail on the user's network. The helper
   downloads the file itself through the relay and skips that step.

Both are small patches in the vendored copy (`app/portablemc/forge.py`), marked
`mc-helper patch`, noted in README (GPL: modified copy).

Test results: **NeoForge 1.21.1 installed end-to-end through the relay with both
patches (102 s).** Forge 1.20.1 / 1.12.2: Forge's site refuses the build machine's test
client (it blocks Python's identity; browsers are fine). How Forge gets tested is the
user's call — see Open question.

Version parsing (my call): PortableMC's NeoForge lookup assumes versions start with
"1."; fix it to handle 26.x (NeoForge numbers releases after the MC version), and
test-install one 26.x pack.

## Versions & loader availability (all through the relay)

- MC releases: Mojang version manifest.
- Fabric: `meta.fabricmc.net/v2/versions/loader/<mc>` (stable loader).
- NeoForge: `maven.neoforged.net` maven-metadata (versions are `<minor>.<patch>.x`
  for MC `1.<minor>.<patch>`; newest stable for that MC).
- Forge: `files.minecraftforge.net/.../promotions_slim.json` (`<mc>-recommended`, else
  `<mc>-latest`).
- New-pack form: pick version, pick loader; only loaders available for that version are
  enabled (checked when the version is chosen).

## Extension

Add hosts: `maven.neoforged.net`, `maven.minecraftforge.net`, `files.minecraftforge.net`,
`repo1.maven.org` (Maven Central, used by Forge installers) — listed one by one, never a
wildcard (my call: keeps the "not an open relay" rule). Hosts found later during testing
are added the same way. Version bump → user reloads / re-signs once at the end.

## Screen

```
 Modpack: [ Survival+ (1.21.1 · Fabric) ▾ ]  [+ New] [Duplicate] [Rename] [Delete]
 ───────────────────────────────────────────────────────────
 [ ▶ Play Survival+ ]   status / progress
 Mods in this pack …                [Update all]
 Add mods [search Modrinth (Fabric, 1.21.1)…]
```
New pack: inline form (name, version dropdown, loader buttons, Create). Delete asks
for confirmation and says the pack goes to deleted-packs.

## Open question

How Forge is tested: on the user's PC (real Firefox), or on the build machine with the
test client identifying as Firefox (needs the user's permission). If neither, Forge
ships marked "untested".

## Left to the builder

API shapes, exact slug rules, form styling, how loader availability is cached, error
wording.
