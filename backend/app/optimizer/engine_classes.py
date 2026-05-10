"""Engine configuration classes for the per-stage sweep.

Three classes the user separates on:
  * CENTER_SINGLE — count=1 stack-mounted engine.
  * CENTER_MULTI  — count in [2, plate.max_mounts]; plate mass adds to payload.
  * RADIAL_ONLY   — count in {2,3,4,6,8}; surface-attached pairs/quads/etc.

Eligibility excludes air-breathing modes, monopropellant-only engines (Puff),
and electric/xenon engines (Dawn). Air-breathers won't fire in vacuum and
the others use propellants the spreadsheet workflow doesn't account for.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from app.models.part import Engine, EngineMode

ROCKETRY_PROPELLANTS: frozenset[str] = frozenset({"LiquidFuel", "Oxidizer", "SolidFuel"})

# KSP symmetry presets the user named. 5/7 omitted — not standard buttons.
RADIAL_COUNTS: tuple[int, ...] = (2, 3, 4, 6, 8)


class EngineClass(StrEnum):
    CENTER_SINGLE = "center_single"
    CENTER_MULTI = "center_multi"
    RADIAL_ONLY = "radial_only"


def _mode_is_eligible(mode: EngineMode) -> bool:
    """Reject air-breathing, monoprop-only, electric/xenon, and SRB modes.

    A rocketry-eligible mode burns LiquidFuel + Oxidizer (and possibly LF
    alone) drawn from external tanks, with no atmospheric intake required.
    Multi-mode engines like RAPIER stay eligible in their closed-cycle
    mode even though their air-breathing mode is rejected — `pick_rocketry_mode`
    iterates the engine's modes and returns the first one passing this check.
    SRBs carry built-in fuel that can't be tank-tuned, so they're deferred
    to phase 2 of the overhaul.
    """
    if mode.is_air_breathing:
        return False
    if mode.engine_kind == "SolidBooster":
        return False
    propellants = {p.name for p in mode.propellants}
    if not propellants:
        return False
    if propellants == {"SolidFuel"}:
        return False
    return propellants.issubset(ROCKETRY_PROPELLANTS)


def pick_rocketry_mode(engine: Engine) -> EngineMode | None:
    """Return the engine's first rocketry-eligible mode, or None.

    Multi-mode engines list air-breathing and closed-cycle modes; we skip
    air-breathing here (they're not the spreadsheet's concern). Single-mode
    LFO engines just return their only mode.
    """
    for mode in engine.modes:
        if _mode_is_eligible(mode):
            return mode
    return None


def _is_pure_radial(engine: Engine) -> bool:
    """True for small surface-mount engines (Twitch, Cub, Puff, Thud, Ant…).

    The cfg-level `surface_attachable` flag is over-permissive — Cheetah,
    Vector, Mastodon, Twin-Boar all set it even though they're primarily
    stack-mounted. The pragmatic dividing line: an engine is "pure radial"
    only if it can surface-attach AND its only stack profile (if any) is
    size0 (0.625m). Anything stack-profiled at 1.25m+ is a stack engine.
    """
    if not engine.surface_attachable:
        return False
    if not engine.bulkhead_profiles:
        return True
    return all(p == "size0" for p in engine.bulkhead_profiles)


def is_engine_eligible(engine: Engine, cls: EngineClass) -> bool:
    """Class-aware eligibility: must have a rocketry mode AND fit the mount.

    Pure-radial engines (per `_is_pure_radial`) only appear in RADIAL_ONLY,
    matching the spreadsheet's purple-row grouping. Stack engines — even
    those flagged surface_attachable in the cfg — only appear in CENTER_*.
    """
    if pick_rocketry_mode(engine) is None:
        return False
    pure_radial = _is_pure_radial(engine)
    if cls == EngineClass.RADIAL_ONLY:
        return pure_radial
    return (not pure_radial) and bool(engine.bulkhead_profiles)


def counts_for_class(cls: EngineClass, plate_max_mounts: int = 1) -> Iterable[int]:
    """Iterate the legal engine counts for the class, in ascending order."""
    if cls == EngineClass.CENTER_SINGLE:
        return (1,)
    if cls == EngineClass.CENTER_MULTI:
        if plate_max_mounts < 2:
            return ()
        return tuple(range(2, plate_max_mounts + 1))
    if cls == EngineClass.RADIAL_ONLY:
        return RADIAL_COUNTS
    return ()
