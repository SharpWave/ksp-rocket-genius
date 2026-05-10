"""Parse KSP `.craft` save files (VAB / SPH ships).

A `.craft` is a cfg-format file with one PART block per part. Each PART has:
    part = <dotted_part_name>_<persistent_int>      # e.g. liquidEngineMini.v2_4294410872
    istg = <int>                                    # stage on which this part activates
    dstg = <int>                                    # stage on which this part decouples / separates

The persistent_int suffix is unique per craft — strip it and dot→underscore
to recover the catalog part_id (which uses underscores: `liquidEngineMini_v2`).

The parser is intentionally naive about staging semantics: it returns the raw
part list and lets the caller decide how to group parts into a "stage." For
parity testing we typically want one specific stage's engines + tanks + the
sum of every other part as `payload_t`, which `extract_stage_payload()` does.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.ksp.cfg_parser import parse_file
from app.models.part import PartCatalog

# Trailing `_<digits>` is the per-craft persistent id KSP assigns each part.
# The body before it is the dotted part name.
_PERSISTENT_SUFFIX_RE = re.compile(r"_\d+$")


@dataclass
class CraftPart:
    part_id: str                  # catalog id (underscored)
    raw_name: str                 # original dotted name from the craft file
    istg: int                     # stage on which this part activates (-1 = never)
    dstg: int                     # stage on which this part decouples (-1 = never)
    sidx: int                     # staging index within `dstg`
    resources: dict[str, float]   # actual resource amounts as saved in the craft
    mod_mass: float               # per-instance dry-mass adjustment from variants (engine plate Short/Long, etc.)

    def wet_mass(self, dry_mass: float, densities: dict[str, float]) -> float:
        m = dry_mass + self.mod_mass
        for r, amount in self.resources.items():
            m += amount * densities.get(r, 0.0)
        return m


@dataclass
class Craft:
    name: str
    parts: list[CraftPart]


def normalize_part_name(raw: str) -> str:
    """Strip the trailing persistent id and convert dots to underscores."""
    stripped = _PERSISTENT_SUFFIX_RE.sub("", raw)
    return stripped.replace(".", "_")


def parse_craft_file(path: Path) -> Craft:
    """Read a .craft file and return the part list (catalog-normalized ids)."""
    nodes = parse_file(path)
    name = ""
    parts: list[CraftPart] = []
    for n in nodes:
        if n.name == "ship":
            # Top-level scalar `ship = <name>` shows up as a node with that name
            # in our parser. Not strictly needed for evaluation.
            continue
        if n.name != "PART":
            continue
        raw = n.get_one("part") or ""
        if not raw:
            continue
        resources: dict[str, float] = {}
        for r in n.find_all("RESOURCE"):
            rname = r.get_one("name")
            amount = r.get_float("amount")
            if rname and amount is not None:
                resources[rname] = amount
        parts.append(CraftPart(
            part_id=normalize_part_name(raw),
            raw_name=raw,
            istg=int(n.get_float("istg", -1) or -1),
            dstg=int(n.get_float("dstg", -1) or -1),
            sidx=int(n.get_float("sidx", -1) or -1),
            resources=resources,
            # `modMass` is the per-instance dry-mass delta KSP applies when the
            # user picks a non-default variant (engine plate Short/Long, tank
            # color skins that change mass, etc.). Default 0 if absent.
            mod_mass=float(n.get_float("modMass", 0.0) or 0.0),
        ))
    return Craft(name=path.stem, parts=parts)


@dataclass
class StagePayload:
    """One stage's worth of parts, ready to feed into `evaluate_stage()`.

    `engines` and `tanks` are user-specified — the caller picks which catalog
    ids count as "the firing engines" and "the burning tanks" for this stage.
    Everything else in the craft contributes its catalog mass to `payload_t`.
    """
    engine_counts: dict[str, int]   # part_id → count among the picked engines
    tank_counts: dict[str, int]     # part_id → count among the picked tanks
    payload_t: float                # sum of every other part's catalog mass
    missing_part_ids: list[str]     # parts whose mass we couldn't resolve


def extract_stage_payload(
    craft: Craft,
    catalog: PartCatalog,
    is_engine: Callable[[CraftPart], bool] | set[str],
    is_tank: Callable[[CraftPart], bool] | set[str],
    is_dropped: Callable[[CraftPart], bool] | None = None,
) -> StagePayload:
    """Decompose a craft into (engines, tanks, payload-mass) for evaluate_stage.

    `is_engine` / `is_tank` can be a `set[str]` of catalog part_ids (every
    matching part counts) or a `Callable(CraftPart) -> bool` for finer
    control (e.g. "the Spark with istg == 2 only").

    `is_dropped` is optional — when provided, parts matching it are skipped
    entirely (treated as having fallen away in an earlier stage). Use this
    for upper-stage parity tests where the lower-stage assembly is gone by
    the time the upper stage ignites.

    Everything that survives `is_dropped` and matches neither engine nor
    tank predicates contributes its per-craft wet mass to `payload_t`.
    """
    engine_pred = (
        is_engine if callable(is_engine)
        else (lambda cp, ids=is_engine: cp.part_id in ids)
    )
    tank_pred = (
        is_tank if callable(is_tank)
        else (lambda cp, ids=is_tank: cp.part_id in ids)
    )

    engine_counts: dict[str, int] = {}
    tank_counts: dict[str, int] = {}
    payload_t = 0.0
    missing: list[str] = []

    for cp in craft.parts:
        if is_dropped is not None and is_dropped(cp):
            continue
        if engine_pred(cp):
            engine_counts[cp.part_id] = engine_counts.get(cp.part_id, 0) + 1
            continue
        if tank_pred(cp):
            tank_counts[cp.part_id] = tank_counts.get(cp.part_id, 0) + 1
            continue
        dry = catalog.part_masses.get(cp.part_id)
        if dry is None:
            missing.append(cp.part_id)
            continue
        # Per-craft wet mass: includes ablator, MonoPropellant, etc. at the
        # actual amounts saved in the craft (handles "drained pre-launch").
        payload_t += cp.wet_mass(dry, catalog.densities)

    return StagePayload(
        engine_counts=engine_counts,
        tank_counts=tank_counts,
        payload_t=payload_t,
        missing_part_ids=missing,
    )
