# MC Helper — progress bars, Modrinth browsing tabs, modpack install (design)

Date: 2026-11-30 · Status: approved in conversation · Builds on the modpacks design

## Intent
Building modpacks needs: seeing progress while things download; browsing Modrinth the way
modrinth.com does (popular first, all pages); content beyond mods (resource packs, shaders,
data packs); and installing whole Modrinth modpacks. All through the existing relay.

## Parts (shipped in this order, each usable on its own)

### 1. Progress bars
- Mods: Install / Update all / Remove report into a shared task state polled by the page;
  bar + text under the list: `Installing Sodium… (2 of 3 files)`, `Updating 4 of 9…`.
  Counts files/steps, not bytes (each file arrives whole from Firefox — byte progress would
  need chunked relay; not doing).
- Play: loader stages on the existing bar — `Getting the Forge installer…`,
  `Setting up Forge — step 3 of 8` (NeoForge same) — via PortableMC's Forge events.

### 2. Tabs: Mods · Resource packs · Shaders · Data packs
- Each tab: installed list (with Update all where Modrinth knows the files) + browse list.
- Browse: Modrinth `/v2/search`, empty query = popular; sort Downloads (default) /
  Followers / Newest / Recently updated; 20 per page; page numbers `‹ 1 2 3 … N ›` like
  modrinth.com. Filtered to the pack's MC version (+ loader for mods).
- Install targets in the pack folder:
  - Mods → `mods/` (as today, with required dependencies).
  - Resource packs → `resourcepacks/` (version filter only).
  - Shaders → `shaderpacks/`. Shaders need Iris (Fabric/NeoForge); tab offers
    "Install Iris" if missing, and says plainly when the pack can't run shaders (e.g. Forge
    without a Modrinth shader mod).
  - Data packs → applied to every world, like Modrinth modpacks do:
    1. if the data pack has a version for the pack's loader → `mods/`;
    2. else install Paxi (if missing and available for the pack) and put the data pack in
       `config/paxi/datapacks/`;
    3. else ask which world → `saves/<world>/datapacks/`.
- Removing anything updates every list showing it immediately (bug the user found: removed
  item still showed "Installed" in search results).

### 3. Modpack search + install
- "Find a modpack" browse (project_type modpack, same paging/sorting).
- Install = download the `.mrpack`, read `modrinth.index.json`: MC version + exact loader
  version from `dependencies` (fabric-loader / neoforge / forge), files (skip
  `env.client == "unsupported"`), verify sha1, copy `overrides/` and `client-overrides/`.
  Creates a new pack in the selector. Progress bar by file.
- Unsupported loader (e.g. Quilt) → clear message.
- Some packs download from github.com / raw.githubusercontent.com / gitlab.com (Modrinth's
  allowed hosts) → extension hosts added (one by one) → one more extension re-sign.

## Constraints / non-goals
- Everything through the relay; testing against real Modrinth needs api.modrinth.com and
  cdn.modrinth.com allowed in the build container.
- No CurseForge, no byte-level progress, no editing a modpack's version after install.
