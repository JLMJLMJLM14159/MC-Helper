"""Minecraft versions and mod loaders (Fabric, NeoForge, Forge), looked up through the relay,
and building the PortableMC version object for a pack."""
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.parse import quote

import portablemc.http as pmc_http

LOADERS = ("fabric", "neoforge", "forge", "vanilla")
LOADER_NAMES = {"fabric": "Fabric", "neoforge": "NeoForge", "forge": "Forge", "vanilla": "Vanilla"}
FLOORS = {"fabric": (1, 14), "neoforge": (1, 20, 1), "forge": (1, 12, 2), "vanilla": (0,)}

MANIFEST_URL = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
FABRIC_URL = "https://meta.fabricmc.net/v2/versions/loader/"
NEOFORGE_URL = "https://maven.neoforged.net/api/maven/latest/version/releases/net%2Fneoforged%2F"
FORGE_PROMOS_URL = "https://files.minecraftforge.net/net/minecraftforge/forge/promotions_slim.json"


def _vtuple(mc: str) -> Tuple[int, ...]:
    try:
        return tuple(int(p) for p in mc.split("."))
    except ValueError:
        return ()


def _get_json(url: str):
    """GET JSON through the relay; None for 4xx 'not found'-style answers."""
    try:
        return pmc_http.http_request("GET", url, accept="application/json").json()
    except pmc_http.HttpError as e:
        if 400 <= e.res.status < 500:
            return None
        raise


def list_releases() -> List[str]:
    data = _get_json(MANIFEST_URL) or {}
    return [v["id"] for v in data.get("versions", []) if v.get("type") == "release"]


def _neoforge_query(mc: str) -> Optional[Tuple[str, str]]:
    """(maven artifact, version prefix) for a Minecraft version."""
    parts = mc.split(".")
    if mc == "1.20.1":
        return "forge", "1.20.1-"
    if parts[0] == "1":
        if len(parts) == 2:
            return "neoforge", f"{parts[1]}.0."
        if len(parts) == 3:
            return "neoforge", f"{parts[1]}.{parts[2]}."
        return None
    if len(parts) == 2:
        return "neoforge", f"{mc}.0."
    if len(parts) == 3:
        return "neoforge", f"{mc}."
    return None


def resolve_loader_version(loader: str, mc: str) -> Optional[str]:
    if loader not in LOADERS:
        raise ValueError(f"Unknown loader: {loader}")
    v = _vtuple(mc)
    if not v or v < FLOORS[loader]:
        return None

    if loader == "vanilla":
        return mc  # every release; nothing extra to install

    if loader == "fabric":
        data = _get_json(FABRIC_URL + quote(mc))
        if not data:
            return None
        stable = [e for e in data if e.get("loader", {}).get("stable")]
        return (stable or data)[0]["loader"]["version"]

    if loader == "neoforge":
        q = _neoforge_query(mc)
        if q is None:
            return None
        artifact, prefix = q
        data = _get_json(f"{NEOFORGE_URL}{artifact}?filter={prefix}")
        version = (data or {}).get("version")
        return version if version and version.startswith(prefix) else None

    promos = (_get_json(FORGE_PROMOS_URL) or {}).get("promos", {})
    return promos.get(f"{mc}-recommended") or promos.get(f"{mc}-latest")


def available_loaders(mc: str) -> Dict[str, Optional[str]]:
    out = {}
    for loader in LOADERS:
        try:
            out[loader] = resolve_loader_version(loader, mc)
        except pmc_http.HttpError as e:
            if e.res.status == 0:
                raise  # Firefox/relay problem, not "this loader doesn't exist"
            out[loader] = None
    return out


def make_version(pack: dict, main_dir: Path, work_dir: Path):
    from portablemc.standard import Context, Version
    from portablemc.fabric import FabricVersion
    from portablemc.forge import ForgeVersion, _NeoForgeVersion

    context = Context(main_dir, work_dir)
    loader, mc, lv = pack["loader"], pack["mc_version"], pack["loader_version"]
    if loader == "fabric":
        return FabricVersion.with_fabric(mc, lv, context=context)
    if loader == "neoforge":
        return _NeoForgeVersion(lv, context=context)
    if loader == "forge":
        return ForgeVersion(f"{mc}-{lv}", context=context)
    if loader == "vanilla":
        return Version(mc, context=context)
    raise ValueError(f"Unknown loader: {loader}")
