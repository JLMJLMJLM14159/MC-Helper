# MC Helper — vanilla modpacks (short design, approved in conversation)

- New loader **Vanilla**: any Minecraft release; loader_version = the MC version; installed with PortableMC `Version(mc)`.
- No Mods tab for vanilla packs; mod installs refused ("Vanilla modpacks can't have mods").
- Resource packs: unchanged.
- Shaders: only Modrinth shaders tagged `vanilla` (core-shader resource packs, 1.17+); installed into `resourcepacks/`; tab note says to enable them in Options → Resource Packs and that BSL/Complementary-style packs need Iris/OptiFine (mods).
- Data packs (1.13+), two choices per pack:
  1. **Use in a new world** (default): downloaded to `<pack>/new-world-datapacks/`; "Show files" opens that folder; hint: Create World → More → Data Packs → drag the files in.
  2. **Add to an existing world**: world picker → `saves/<world>/datapacks/`; packs tagged `worldgen` warn "Terrain packs only change chunks you haven't explored yet."
- Browse results carry a `worldgen` flag (Modrinth category).
- Modded packs unchanged (mods/ → Paxi → world).
