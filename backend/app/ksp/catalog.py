"""Build a PartCatalog by walking GameData/**/*.cfg.

Caches the result to backend/app/cache/catalog.pkl, keyed on a hash of
(path, mtime, size) for every .cfg under GameData.
"""

from __future__ import annotations

import hashlib
import logging
import pickle
from datetime import datetime
from pathlib import Path

from app.models.part import Engine, EnginePlate, EngineMode, IspKey, PartCatalog, Propellant, Tank
from app.physics.calibers import diameter_for_part

from .cfg_parser import CfgNode, parse_file
from .localization import load_localizations, resolve
from .resources import load_resource_densities

log = logging.getLogger(__name__)

CACHE_PATH = Path(__file__).resolve().parent.parent / "cache" / "catalog.pkl"

# Bump when catalog schema changes so old caches invalidate.
_CACHE_VERSION = 4


def _parse_bulkhead_profiles(part: CfgNode) -> tuple[list[str], bool]:
    """Parse `bulkheadProfiles = a, b, c`. Returns (stack_profiles, surface_attachable).
    `srf` is split out into the surface_attachable flag. Order is preserved."""
    raw = part.get_one("bulkheadProfiles") or ""
    if not raw:
        return [], False
    profiles = [p.strip() for p in raw.split(",") if p.strip()]
    surface = "srf" in profiles
    stack = [p for p in profiles if p != "srf"]
    return stack, surface


def _parse_stack_length(part: CfgNode) -> float:
    """Length along stack axis from node_stack_top - node_stack_bottom Y component.

    KSP node format: `x, y, z, normal_x, normal_y, normal_z[, size]`.
    """
    def _y(key: str) -> float | None:
        s = part.get_one(key)
        if not s:
            return None
        try:
            return float(s.split(",")[1].strip())
        except (IndexError, ValueError):
            return None

    top = _y("node_stack_top")
    bot = _y("node_stack_bottom")
    if top is None or bot is None:
        return 0.0
    return abs(top - bot)


def _parse_curve(node: CfgNode | None) -> list[IspKey]:
    """Parse an atmosphereCurve { key = P I [tin tout] ... } block."""
    if node is None:
        return []
    keys: list[IspKey] = []
    for raw in node.values.get("key", []):
        parts = raw.split()
        if len(parts) < 2:
            continue
        try:
            p = float(parts[0])
            i = float(parts[1])
        except ValueError:
            continue
        keys.append(IspKey(pressure_atm=p, isp_s=i))
    return keys


def _parse_propellants(eng_module: CfgNode) -> list[Propellant]:
    out: list[Propellant] = []
    for p in eng_module.find_all("PROPELLANT"):
        name = p.get_one("name")
        ratio = p.get_float("ratio", 1.0)
        if not name or ratio is None:
            continue
        ignore = (p.get_one("ignoreForIsp") or "").lower() == "true"
        out.append(Propellant(name=name, ratio=ratio, ignore_for_isp=ignore))
    return out


def _engine_kind_from_module(eng_module: CfgNode) -> str:
    return eng_module.get_one("EngineType") or "LiquidFuel"


def _build_mode(eng_module: CfgNode, mode_id: str = "default", display: str | None = None) -> EngineMode | None:
    max_thrust = eng_module.get_float("maxThrust")
    if max_thrust is None:
        return None
    curve = _parse_curve(eng_module.find_first("atmosphereCurve"))
    if not curve:
        return None
    propellants = _parse_propellants(eng_module)
    if not propellants:
        return None
    kind_str = _engine_kind_from_module(eng_module)
    kind = kind_str if kind_str in ("LiquidFuel", "SolidBooster", "Turbine", "Electric") else "Other"
    locked = (eng_module.get_one("throttleLocked") or "").lower() == "true"
    return EngineMode(
        mode_id=mode_id,
        display_name=display,
        max_thrust_kn=max_thrust,
        isp_curve=curve,
        propellants=propellants,
        engine_kind=kind,  # type: ignore[arg-type]
        throttle_locked=locked,
    )


def _engine_modules(part: CfgNode) -> list[CfgNode]:
    return [
        m
        for m in part.find_all("MODULE")
        if (m.get_one("name") or "").startswith("ModuleEngines")
    ]


def _multimode_module(part: CfgNode) -> CfgNode | None:
    for m in part.find_all("MODULE"):
        if m.get_one("name") == "MultiModeEngine":
            return m
    return None


def _builtin_fuel(part: CfgNode) -> dict[str, float]:
    """Return PART-level RESOURCE amounts (i.e., SRB built-in fuel)."""
    out: dict[str, float] = {}
    for r in part.find_all("RESOURCE"):
        name = r.get_one("name")
        amount = r.get_float("amount")
        if name and amount:
            out[name] = amount
    return out


def _resolve_title(part: CfgNode, fallback_part_id: str, loc: dict[str, str]) -> str:
    title = part.get_one("title")
    resolved = resolve(loc, title)
    if not resolved or resolved.startswith("#"):
        return fallback_part_id
    return resolved


def _build_engine(part: CfgNode, loc: dict[str, str]) -> Engine | None:
    name = part.get_one("name")
    mass = part.get_float("mass")
    cost = part.get_float("cost", 0.0)
    if not name or mass is None:
        return None
    modules = _engine_modules(part)
    if not modules:
        return None

    multi = _multimode_module(part)
    modes: list[EngineMode] = []
    if multi:
        primary_id = multi.get_one("primaryEngineID") or "primary"
        secondary_id = multi.get_one("secondaryEngineID") or "secondary"
        primary_disp = multi.get_one("primaryEngineModeDisplayName")
        secondary_disp = multi.get_one("secondaryEngineModeDisplayName")
        for m in modules:
            mid = m.get_one("engineID")
            if mid == primary_id:
                mode = _build_mode(m, primary_id, primary_disp)
            elif mid == secondary_id:
                mode = _build_mode(m, secondary_id, secondary_disp)
            else:
                mode = _build_mode(m, mid or "default")
            if mode:
                modes.append(mode)
    else:
        for m in modules:
            mode = _build_mode(m)
            if mode:
                modes.append(mode)

    if not modes:
        return None

    profiles, surface = _parse_bulkhead_profiles(part)
    return Engine(
        part_id=name,
        title=_resolve_title(part, name, loc),
        mass_t=mass,
        cost=cost or 0.0,
        modes=modes,
        builtin_fuel=_builtin_fuel(part) if any(m.engine_kind == "SolidBooster" for m in modes) else {},
        bulkhead_profiles=profiles,
        length_m=_parse_stack_length(part),
        surface_attachable=surface,
    )


def _build_engine_plate(part: CfgNode, loc: dict[str, str]) -> EnginePlate | None:
    """Recognise engine plates: `ModuleDecouple` with `isEnginePlate = true`,
    plus a `ModuleDynamicNodes` carrying NODE_SETs that map symmetry → count.
    The `isEnginePlate` flag is KSP's own marker — separates real plates
    (EP-12, EP-25, …) from rotors / turboshafts that share `ModuleDynamicNodes`.
    """
    name = part.get_one("name")
    mass = part.get_float("mass")
    if not name or mass is None:
        return None
    decouple = next(
        (m for m in part.find_all("MODULE") if m.get_one("name") == "ModuleDecouple"),
        None,
    )
    if decouple is None or (decouple.get_one("isEnginePlate") or "").lower() != "true":
        return None
    dyn = next(
        (m for m in part.find_all("MODULE") if m.get_one("name") == "ModuleDynamicNodes"),
        None,
    )
    if dyn is None:
        return None
    counts = [
        int(c) for ns in dyn.find_all("NODE_SET")
        if (c := ns.get_float("SetCount")) is not None and c > 1
    ]
    if not counts:
        return None
    profiles, _surface = _parse_bulkhead_profiles(part)
    return EnginePlate(
        part_id=name,
        title=_resolve_title(part, name, loc),
        mass_t=mass,
        top_diameter_m=diameter_for_part(profiles),
        max_mounts=max(counts),
        bulkhead_profiles=profiles,
    )


_TANK_CATEGORIES = {"FuelTank"}


def _build_tank(part: CfgNode, fuel_resources: set[str], loc: dict[str, str]) -> Tank | None:
    name = part.get_one("name")
    mass = part.get_float("mass")
    cost = part.get_float("cost", 0.0)
    if not name or mass is None:
        return None
    # Only treat parts whose primary category is FuelTank as tanks. This
    # filters out command pods and cockpits that ship with a few units of
    # MonoPropellant.
    if (part.get_one("category") or "") not in _TANK_CATEGORIES:
        return None
    capacities: dict[str, float] = {}
    for r in part.find_all("RESOURCE"):
        rname = r.get_one("name")
        amount = r.get_float("amount")
        if rname in fuel_resources and amount is not None and amount > 0:
            capacities[rname] = amount
    if not capacities:
        return None
    profiles, surface = _parse_bulkhead_profiles(part)
    return Tank(
        part_id=name,
        title=_resolve_title(part, name, loc),
        dry_mass_t=mass,
        cost=cost or 0.0,
        capacities=capacities,
        bulkhead_profiles=profiles,
        length_m=_parse_stack_length(part),
        surface_attachable=surface,
    )


# Resources we count as "fuel" for the purposes of identifying tanks vs.
# inert resource containers (batteries, ore tanks, ablator, etc.).
FUEL_RESOURCES = {
    "LiquidFuel",
    "Oxidizer",
    "SolidFuel",
    "MonoPropellant",
    "XenonGas",
}


def _has_mm_patches(text: str) -> bool:
    return "@PART[" in text or "+PART[" in text or "!PART[" in text


def _dedup_by_title(parts):
    """Among parts sharing a display title, keep the _v2 variant if present."""
    by_title: dict[str, object] = {}
    for p in parts:
        existing = by_title.get(p.title)
        if existing is None:
            by_title[p.title] = p
            continue
        # Prefer the _v2 version.
        if "_v2" in p.part_id and "_v2" not in getattr(existing, "part_id", ""):
            by_title[p.title] = p
    return list(by_title.values())  # type: ignore[return-value]


def _hash_install(gamedata: Path) -> str:
    h = hashlib.sha1()
    h.update(f"v{_CACHE_VERSION}|".encode("utf-8"))  # invalidate on schema bumps
    for p in sorted(gamedata.rglob("*.cfg")):
        try:
            st = p.stat()
        except OSError:
            continue
        h.update(str(p).encode("utf-8"))
        h.update(str(int(st.st_mtime)).encode("utf-8"))
        h.update(str(st.st_size).encode("utf-8"))
    return h.hexdigest()


def build_catalog(install_path: Path, *, use_cache: bool = True) -> PartCatalog:
    """Walk an install and build a PartCatalog. Uses pickle cache when fresh."""
    gamedata = install_path / "GameData"
    if not gamedata.is_dir():
        raise FileNotFoundError(f"No GameData directory at {gamedata}")

    cache_key = _hash_install(gamedata)
    if use_cache and CACHE_PATH.exists():
        try:
            with CACHE_PATH.open("rb") as f:
                cached_key, catalog = pickle.load(f)
            if cached_key == cache_key:
                return catalog
        except (pickle.PickleError, OSError, EOFError):
            pass

    log.info("Parsing KSP install at %s", install_path)
    densities = load_resource_densities(gamedata)
    loc = load_localizations(gamedata)
    engines_by_id: dict[str, Engine] = {}
    tanks_by_id: dict[str, Tank] = {}
    plates_by_id: dict[str, EnginePlate] = {}
    part_masses: dict[str, float] = {}
    has_mm = False

    # Walk Squad first so stock parts win on duplicate part_ids.
    squad = gamedata / "Squad"
    paths: list[Path] = []
    if squad.is_dir():
        paths.extend(sorted(squad.rglob("*.cfg")))
    paths.extend(sorted(p for p in gamedata.rglob("*.cfg") if not p.is_relative_to(squad)))

    for cfg in paths:
        try:
            raw = cfg.read_bytes().decode("utf-8-sig", errors="replace")
        except OSError:
            continue
        if not has_mm and _has_mm_patches(raw):
            has_mm = True
        try:
            nodes = parse_file(cfg)
        except Exception as e:
            # Most failures are malformed mod cfgs (mismatched braces) we'd
            # ignore anyway since they're MM patches.
            log.debug("Failed to parse %s: %s", cfg, e)
            continue
        for n in nodes:
            if n.name != "PART":
                continue
            # Capture every part's DRY mass. Wet mass is computed per-craft
            # from the craft file's RESOURCE blocks (because amounts can be
            # drained pre-launch and the catalog only knows the maxAmount).
            pname = n.get_one("name")
            pmass = n.get_float("mass")
            if pname and pmass is not None and pname not in part_masses:
                part_masses[pname] = pmass
            # Respect KSP's `category` field. Some parts (e.g. FL-C1000 from
            # Making History) have category=FuelTank but also ship with a
            # tiny built-in sepratron module. The user thinks of them as
            # tanks, so do we.
            category = n.get_one("category") or ""
            if category == "FuelTank":
                tank = _build_tank(n, FUEL_RESOURCES, loc)
                if tank is not None:
                    tanks_by_id.setdefault(tank.part_id, tank)
                continue
            plate = _build_engine_plate(n, loc)
            if plate is not None:
                plates_by_id.setdefault(plate.part_id, plate)
                continue
            engine = _build_engine(n, loc)
            if engine is not None:
                engines_by_id.setdefault(engine.part_id, engine)
                continue
            tank = _build_tank(n, FUEL_RESOURCES, loc)
            if tank is not None:
                tanks_by_id.setdefault(tank.part_id, tank)

    # Second pass dedup: legacy parts (like solidBooster) and modernized _v2
    # variants (solidBooster_v2) share the same title. Prefer the _v2.
    engines = _dedup_by_title(engines_by_id.values())
    tanks = _dedup_by_title(tanks_by_id.values())

    catalog = PartCatalog(
        engines=engines,
        tanks=tanks,
        engine_plates=sorted(plates_by_id.values(), key=lambda p: (p.top_diameter_m, p.title)),
        part_masses=part_masses,
        densities=densities,
        install_path=str(install_path),
        parsed_at=datetime.now(),
        has_module_manager_patches=has_mm,
    )

    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    try:
        with CACHE_PATH.open("wb") as f:
            pickle.dump((cache_key, catalog), f)
    except OSError as e:
        log.warning("Failed to write catalog cache: %s", e)

    return catalog


def main() -> None:
    """CLI smoke test: print catalog summary."""
    import logging as _logging

    _logging.basicConfig(level=_logging.INFO, format="%(message)s")

    from .install_locator import find_install

    install = find_install()
    if install is None:
        print("No KSP install found. Set KSP_PATH or place install in a default Steam location.")
        return
    print(f"Using install: {install}")
    catalog = build_catalog(install)
    print(f"Engines: {len(catalog.engines)}")
    print(f"Tanks:   {len(catalog.tanks)}")
    print(f"Resources with density: {len(catalog.densities)}")
    print(f"Module Manager patches detected: {catalog.has_module_manager_patches}")
    print()
    print("Sample engines:")
    for e in catalog.engines[:5]:
        modes = ", ".join(f"{m.mode_id}({m.engine_kind})" for m in e.modes)
        vac_isp = e.modes[0].isp_at(0.0)
        print(f"  {e.part_id:30s} mass={e.mass_t:5.2f}t  thrust={e.modes[0].max_thrust_kn:6.1f}kN  vac_isp={vac_isp:6.1f}  modes=[{modes}]")
    print()
    print("Sample tanks:")
    for t in catalog.tanks[:5]:
        wet = t.wet_mass_t(catalog.densities)
        ratio = t.dry_mass_t / wet if wet > 0 else 0
        caps = ", ".join(f"{k}={v:g}" for k, v in t.capacities.items())
        print(f"  {t.part_id:30s} dry={t.dry_mass_t:5.2f}t  wet={wet:5.2f}t  dry/wet={ratio:.3f}  caps=[{caps}]")


if __name__ == "__main__":
    main()
