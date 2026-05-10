"""Continuous-fuel engine efficiency sweep.

Replicates the user's spreadsheet methodology: for each `(engine, count)`,
solve for the heaviest fuel-tank wet mass that pins the stage's initial
TWR exactly at the user's minimum, run Tsiolkovsky to get dV, and rank by
`efficiency = dV / (engine_mass × count + tank_wet_mass)`.

Two modes:
  * `vac_only`  — vacuum thrust + vacuum Isp throughout (matches the
                   spreadsheet's eff-V column for parity tests).
  * `atm_vac`   — sea-level thrust for the TWR check (binding at ignition)
                   but vacuum Isp for the dV calc (the user's chosen blend
                   for ascent stages, slightly more optimistic than the
                   spreadsheet's pure-ATM eff-A column).

Returns up to 3 best-per-class options. Within a class, each engine's
count is hill-climbed until efficiency declines, then the per-engine peak
is the row that engine contributes to the leaderboard.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from app.models.part import Engine, EngineMode, PartCatalog
from app.optimizer.engine_classes import (
    EngineClass,
    counts_for_class,
    is_engine_eligible,
    pick_rocketry_mode,
)
from app.physics.bodies import G0, gravity
from app.physics.tank_factors import waste_factor_for_engine

SweepMode = Literal["vac_only", "atm_vac"]
RADIAL_HYBRID_COUNTS: tuple[int, ...] = (2, 3, 4, 6, 8)


@dataclass
class HybridEfficiency:
    """One (center engine + radial engine) hybrid configuration.

    Like EngineEfficiency but with two engine groups firing in parallel.
    `center_count >= 2` implies a plate is in use; the caller passes in the
    plate's mass via `plate_mass_t` of the sweep call.
    """
    center_engine_part_id: str
    center_engine_title: str
    center_count: int
    radial_engine_part_id: str
    radial_engine_title: str
    radial_count: int
    eff: float
    dv: float
    fuel_wet_t: float
    tank_dry_t: float
    thrust_kn: float            # combined center + radial
    isp_eff_s: float            # thrust-weighted vacuum Isp
    twr_kerbin_init: float
    twr_body_init: float | None
    body: str | None
    binding: Literal["kerbin", "body"]


@dataclass
class EngineEfficiency:
    engine_part_id: str
    engine_title: str
    count: int
    eff: float                  # dV / (engine_mass × count + tank_wet)
    dv: float                   # m/s
    fuel_wet_t: float           # tank wet mass that pins the binding TWR
    tank_dry_t: float
    thrust_kn: float            # value used for the TWR check (env-dependent)
    isp_s: float                # value used for the dV calc (vacuum Isp)
    twr_kerbin_init: float      # TWR at Kerbin gravity, achieved at ignition
    twr_body_init: float | None # TWR at `body` gravity (None when no body constraint)
    body: str | None            # body name when a body TWR was specified
    binding: Literal["kerbin", "body"]


def _twr_thrust(mode: EngineMode, sweep: SweepMode) -> float:
    """Thrust used for the TWR check.

    Vacuum for `vac_only`. Sea-level for `atm_vac` — KSP scales thrust by
    `Isp(P) / Isp(0)`, so a Reliant rated at 240 kN delivers ~205 kN at SL.
    """
    if sweep == "vac_only":
        return mode.max_thrust_kn
    isp_vac = mode.isp_at(0.0)
    isp_atm = mode.isp_at(1.0)
    if isp_vac <= 0:
        return mode.max_thrust_kn
    return mode.max_thrust_kn * (isp_atm / isp_vac)


def compute_engine_efficiency(
    engine: Engine,
    count: int,
    payload_t: float,
    twr_kerbin: float,
    sweep: SweepMode,
    tank_waste_factor: float,
    *,
    twr_body: float | None = None,
    body: str = "kerbin",
) -> EngineEfficiency | None:
    """Pin the binding TWR, solve for tank wet mass, return the efficiency tuple.

    Two TWR constraints are honored:
      * `twr_kerbin` — TWR computed at Kerbin gravity (always-on burn-time floor).
      * `twr_body` — optional, TWR at `body`'s gravity (must lift off there).
    The binding constraint is whichever demands more thrust per ton; both are
    reported on the result so the UI can show TWR(K) and TWR(body) side by side.

    Returns None when the engine + count cannot lift `payload_t` at the binding
    requirement, or when the engine has no rocketry-eligible mode.
    """
    if count <= 0 or twr_kerbin <= 0:
        return None
    mode = pick_rocketry_mode(engine)
    if mode is None:
        return None

    isp_vac = mode.isp_at(0.0)
    if isp_vac <= 0:
        return None

    g_kerbin = gravity("kerbin")
    a_kerbin = twr_kerbin * g_kerbin
    if twr_body is not None and twr_body > 0:
        a_body = twr_body * gravity(body)
        if a_body > a_kerbin:
            a_min = a_body
            binding: Literal["kerbin", "body"] = "body"
        else:
            a_min = a_kerbin
            binding = "kerbin"
    else:
        a_min = a_kerbin
        binding = "kerbin"

    twr_thrust_kn = count * _twr_thrust(mode, sweep)
    m_initial_t = twr_thrust_kn / a_min
    fuel_wet = m_initial_t - count * engine.mass_t - payload_t
    if fuel_wet <= 0:
        return None

    tank_dry = fuel_wet / tank_waste_factor
    m_dry_t = count * engine.mass_t + tank_dry + payload_t
    if m_dry_t <= 0 or m_initial_t <= m_dry_t:
        return None

    dv = isp_vac * G0 * math.log(m_initial_t / m_dry_t)
    hardware_t = count * engine.mass_t + fuel_wet
    eff = dv / hardware_t if hardware_t > 0 else 0.0

    # Achieved TWR at each reference gravity, given the m_initial we pinned.
    achieved_a = twr_thrust_kn / m_initial_t  # equals a_min by construction
    twr_kerbin_init = achieved_a / g_kerbin
    twr_body_init = (
        achieved_a / gravity(body) if (twr_body is not None and twr_body > 0) else None
    )

    return EngineEfficiency(
        engine_part_id=engine.part_id,
        engine_title=engine.title,
        count=count,
        eff=eff,
        dv=dv,
        fuel_wet_t=fuel_wet,
        tank_dry_t=tank_dry,
        thrust_kn=twr_thrust_kn,
        isp_s=isp_vac,
        twr_kerbin_init=twr_kerbin_init,
        twr_body_init=twr_body_init,
        body=body if (twr_body is not None and twr_body > 0) else None,
        binding=binding,
    )


def _engine_peak_in_class(
    engine: Engine,
    cls: EngineClass,
    payload_t: float,
    twr_kerbin: float,
    sweep: SweepMode,
    plate_max_mounts: int,
    twr_body: float | None,
    body: str,
) -> EngineEfficiency | None:
    """Hill-climb counts; return the engine's peak efficiency row, or None."""
    waste = waste_factor_for_engine(engine)
    best: EngineEfficiency | None = None
    for count in counts_for_class(cls, plate_max_mounts):
        result = compute_engine_efficiency(
            engine, count, payload_t, twr_kerbin, sweep, waste,
            twr_body=twr_body, body=body,
        )
        if result is None:
            continue
        if best is None or result.eff > best.eff:
            best = result
            continue
        break
    return best


def class_sweep(
    catalog: PartCatalog,
    cls: EngineClass,
    payload_t: float,
    twr_kerbin: float,
    sweep: SweepMode,
    *,
    plate_mass_t: float = 0.0,
    plate_max_mounts: int = 1,
    allowed_engines: set[str] | None = None,
    top_k: int = 3,
    twr_body: float | None = None,
    body: str = "kerbin",
) -> list[EngineEfficiency]:
    """Compute the top-K engines for the class, sorted by peak efficiency.

    For CENTER_MULTI, the plate's mass is added to `payload_t` before the
    per-engine sweep. The plate is effectively another piece of payload
    sitting between the user's payload and the engines.
    """
    if cls == EngineClass.CENTER_MULTI:
        if plate_max_mounts < 2:
            return []
        effective_payload = payload_t + plate_mass_t
    else:
        effective_payload = payload_t

    rows: list[EngineEfficiency] = []
    for engine in catalog.engines:
        if not is_engine_eligible(engine, cls):
            continue
        if allowed_engines is not None and engine.part_id not in allowed_engines:
            continue
        peak = _engine_peak_in_class(
            engine, cls, effective_payload, twr_kerbin, sweep,
            plate_max_mounts, twr_body, body,
        )
        if peak is not None:
            rows.append(peak)

    rows.sort(key=lambda r: r.eff, reverse=True)
    return rows[:top_k]


# ---------------------------------------------------------------------------
# Hybrid sweep: center engine(s) + radial pair(s) firing in parallel
# ---------------------------------------------------------------------------


def compute_hybrid_efficiency(
    center_engine: Engine,
    center_count: int,
    radial_engine: Engine,
    radial_count: int,
    payload_t: float,
    twr_kerbin: float,
    sweep: SweepMode,
    tank_waste_factor: float,
    *,
    twr_body: float | None = None,
    body: str = "kerbin",
) -> HybridEfficiency | None:
    """TWR-pin a hybrid (center + radial) stage and compute its efficiency.

    Both engine groups fire from t=0 in parallel. Effective Isp is the
    thrust-weighted harmonic mean (correct for parallel rocket engines).
    Returns None when the combined thrust can't lift the payload at the
    binding TWR or when either engine has no rocketry-eligible mode.
    """
    if center_count <= 0 or radial_count <= 0 or twr_kerbin <= 0:
        return None
    cm = pick_rocketry_mode(center_engine)
    rm = pick_rocketry_mode(radial_engine)
    if cm is None or rm is None:
        return None
    isp_c = cm.isp_at(0.0)
    isp_r = rm.isp_at(0.0)
    if isp_c <= 0 or isp_r <= 0:
        return None

    # Per-group thrust at the TWR-check pressure.
    t_c = center_count * _twr_thrust(cm, sweep)
    t_r = radial_count * _twr_thrust(rm, sweep)
    twr_thrust_total = t_c + t_r
    if twr_thrust_total <= 0:
        return None

    # Binding-TWR acceleration (same logic as the single-engine path).
    g_kerbin = gravity("kerbin")
    a_kerbin = twr_kerbin * g_kerbin
    if twr_body is not None and twr_body > 0:
        a_body = twr_body * gravity(body)
        if a_body > a_kerbin:
            a_min, binding = a_body, "body"
        else:
            a_min, binding = a_kerbin, "kerbin"
    else:
        a_min, binding = a_kerbin, "kerbin"

    m_initial_t = twr_thrust_total / a_min
    engine_total_t = center_count * center_engine.mass_t + radial_count * radial_engine.mass_t
    fuel_wet = m_initial_t - engine_total_t - payload_t
    if fuel_wet <= 0:
        return None

    tank_dry = fuel_wet / tank_waste_factor
    m_dry_t = engine_total_t + tank_dry + payload_t
    if m_dry_t <= 0 or m_initial_t <= m_dry_t:
        return None

    # Thrust-weighted vacuum Isp (parallel engines, harmonic mean weighted by thrust).
    # Use vacuum-thrust shares so Isp doesn't shift with the env mode (we only
    # care about the dV-integration Isp here, which is always vacuum).
    t_c_vac = center_count * cm.max_thrust_kn
    t_r_vac = radial_count * rm.max_thrust_kn
    inv = (t_c_vac / isp_c) + (t_r_vac / isp_r)
    isp_eff = (t_c_vac + t_r_vac) / inv if inv > 0 else 0.0
    if isp_eff <= 0:
        return None

    dv = isp_eff * G0 * math.log(m_initial_t / m_dry_t)
    eff = dv / (engine_total_t + fuel_wet) if (engine_total_t + fuel_wet) > 0 else 0.0

    achieved_a = twr_thrust_total / m_initial_t  # = a_min by construction
    twr_kerbin_init = achieved_a / g_kerbin
    twr_body_init = (
        achieved_a / gravity(body) if (twr_body is not None and twr_body > 0) else None
    )

    return HybridEfficiency(
        center_engine_part_id=center_engine.part_id,
        center_engine_title=center_engine.title,
        center_count=center_count,
        radial_engine_part_id=radial_engine.part_id,
        radial_engine_title=radial_engine.title,
        radial_count=radial_count,
        eff=eff,
        dv=dv,
        fuel_wet_t=fuel_wet,
        tank_dry_t=tank_dry,
        thrust_kn=twr_thrust_total,
        isp_eff_s=isp_eff,
        twr_kerbin_init=twr_kerbin_init,
        twr_body_init=twr_body_init,
        body=body if (twr_body is not None and twr_body > 0) else None,
        binding=binding,
    )


def _hybrid_pair_peak(
    center_engine: Engine,
    radial_engine: Engine,
    payload_t: float,
    twr_kerbin: float,
    sweep: SweepMode,
    plate_mass_t: float,
    plate_max_mounts: int,
    twr_body: float | None,
    body: str,
) -> HybridEfficiency | None:
    """For one (center, radial) engine pair, find the (Nc, Nr) that maximises
    efficiency. Sweeps every valid count combination; the search space is
    small (≤ plate_max_mounts × 5) so a full enumeration is cheap and avoids
    the local-maximum risks of a 2-D hill-climb.
    """
    waste = waste_factor_for_engine(center_engine)
    # Center-count options: always 1 (single, no plate); plus 2..plate_max if a plate is provided.
    center_counts: list[int] = [1]
    if plate_max_mounts >= 2:
        center_counts.extend(range(2, plate_max_mounts + 1))

    best: HybridEfficiency | None = None
    for nc in center_counts:
        # Plate mass adds to effective payload only when nc >= 2 (the plate is physically
        # present only when clustering). nc == 1 = engine bolts directly to the bottom node.
        eff_payload = payload_t + (plate_mass_t if nc >= 2 else 0.0)
        for nr in RADIAL_HYBRID_COUNTS:
            r = compute_hybrid_efficiency(
                center_engine, nc, radial_engine, nr,
                eff_payload, twr_kerbin, sweep, waste,
                twr_body=twr_body, body=body,
            )
            if r is None:
                continue
            if best is None or r.eff > best.eff:
                best = r
    return best


def hybrid_sweep(
    catalog: PartCatalog,
    payload_t: float,
    twr_kerbin: float,
    sweep: SweepMode,
    *,
    plate_mass_t: float = 0.0,
    plate_max_mounts: int = 1,
    allowed_engines: set[str] | None = None,
    top_k: int = 3,
    twr_body: float | None = None,
    body: str = "kerbin",
) -> list[HybridEfficiency]:
    """Top-K hybrid (center + radial) configs, sorted by peak efficiency.

    Center eligibility uses the CENTER_SINGLE class rule; radial eligibility
    uses RADIAL_ONLY. For each (center, radial) pair, we find its peak across
    all (Nc, Nr) combos; rank pairs by their peak. One ranked list — the
    user picks plate-or-no-plate-mounted center via the optimum count.
    """
    rows: list[HybridEfficiency] = []
    for c_engine in catalog.engines:
        if not is_engine_eligible(c_engine, EngineClass.CENTER_SINGLE):
            continue
        if allowed_engines is not None and c_engine.part_id not in allowed_engines:
            continue
        for r_engine in catalog.engines:
            if not is_engine_eligible(r_engine, EngineClass.RADIAL_ONLY):
                continue
            if allowed_engines is not None and r_engine.part_id not in allowed_engines:
                continue
            peak = _hybrid_pair_peak(
                c_engine, r_engine, payload_t, twr_kerbin, sweep,
                plate_mass_t, plate_max_mounts, twr_body, body,
            )
            if peak is not None:
                rows.append(peak)

    rows.sort(key=lambda r: r.eff, reverse=True)
    return rows[:top_k]
