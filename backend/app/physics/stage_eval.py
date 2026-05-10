"""Single-stage evaluator.

Given a stage built from real catalog parts, compute dV (Tsiolkovsky),
TWR at ignition and burnout, burn time, and basic warnings.

We treat engines as a thrust-weighted cluster: total thrust = sum of each
engine's max thrust × count; effective Isp at the stage's environment is
the thrust-weighted harmonic mean.

For solid boosters, the "fuel" is built into the engine itself (SRBs ship
with fixed solid fuel and can't accept external propellant). External fuel
tanks are ignored for SRB-only stages and SRB built-in fuel is excluded
when external engines are also present (mixing SRB and LFO in one stage
is a UI-level error which we surface as a warning).
"""

from __future__ import annotations

import math

from app.models.part import Engine, EngineMode, PartCatalog, Tank
from app.models.stage import (
    BoosterPair,
    EngineGroup,
    Environment,
    StackElementKind,
    StageEvaluation,
    StageInput,
    TankGroup,
)
from app.physics.calibers import diameter_for_part, diameter_for_profile

# Engine-plate dry-mass overhead, kept for the legacy candidates.py optimizer
# that still imports it. The new per-stage flow folds plate mass into payload
# at the API layer (the user picks a specific plate from the catalog), so
# evaluate_stage no longer auto-applies this — see the loop below.
_ENGINE_PLATE_MASS_BY_DIAM: dict[float, float] = {
    0.625: 0.04,
    1.25:  0.07,
    1.875: 0.10,
    2.5:   0.20,
    3.75:  0.40,
    5.0:   0.60,
}


def _engine_plate_mass(eng_diam: float) -> float:
    """Plate mass (t) for a multi-engine cluster at the given engine caliber."""
    if eng_diam <= 0:
        return 0.20
    nearest = min(_ENGINE_PLATE_MASS_BY_DIAM.keys(), key=lambda d: abs(d - eng_diam))
    return _ENGINE_PLATE_MASS_BY_DIAM[nearest]

from .bodies import G0, gravity


def _select_mode(engine: Engine, mode_id: str | None) -> EngineMode:
    if mode_id is not None:
        for m in engine.modes:
            if m.mode_id == mode_id:
                return m
    # No mode_id requested: prefer the first non-air-breathing mode so
    # multi-mode engines (RAPIER's closed-cycle, Panther's wet, etc.) don't
    # silently fall back to a jet mode that produces no thrust in vacuum.
    for m in engine.modes:
        if not m.is_air_breathing:
            return m
    return engine.modes[0]


def _pressure_for_env(env: Environment) -> float:
    """Atmospheric pressure (atm) used for ISP evaluation in this environment.

    For `atm_to_vac` legs (the launch from Kerbin), KSP-community-rule-of-
    thumb is that an effective Isp blend of ~70% atm + ~30% vac approximates
    a typical gravity-turn ascent. Empirically this matches ~0.18 atm.
    """
    if env == "atm":
        return 1.0
    if env == "vac":
        return 0.0
    return 0.18


def _resolve_engine(catalog: PartCatalog, part_id: str) -> Engine:
    for e in catalog.engines:
        if e.part_id == part_id:
            return e
    raise KeyError(f"Engine not found in catalog: {part_id}")


def _resolve_tank(catalog: PartCatalog, part_id: str) -> Tank:
    for t in catalog.tanks:
        if t.part_id == part_id:
            return t
    raise KeyError(f"Tank not found in catalog: {part_id}")


def _engine_propellants_use_external_fuel(mode: EngineMode) -> bool:
    """True for LFO-style engines that drink from tanks; False for SRBs."""
    return not (mode.engine_kind == "SolidBooster")


def _compatible_fuel_resources(modes: list[EngineMode]) -> set[str]:
    """Resources any engine in this stage actually consumes."""
    res: set[str] = set()
    for m in modes:
        for p in m.propellants:
            if p.name == "IntakeAir":
                continue
            res.add(p.name)
    return res


def _isp_at_env(mode: EngineMode, env: Environment) -> float:
    """ISP at the stage's environment, with the launch-leg blend rule."""
    if env == "atm_to_vac":
        return 0.7 * mode.isp_at(1.0) + 0.3 * mode.isp_at(0.0)
    return mode.isp_at(_pressure_for_env(env))


def _thrust_at_pressure(mode: EngineMode, pressure_atm: float) -> float:
    """Engine thrust at given atmospheric pressure.

    KSP scales thrust by `Isp(P) / Isp(0)` — so an engine with vac Isp 310 and
    atm Isp 265 produces 265/310 = 86% of its `maxThrust` rating at sea level.
    Using `maxThrust` directly (vacuum thrust) overstates TWR for atmospheric
    burns; this is the canonical fix.
    """
    isp_p = mode.isp_at(pressure_atm)
    isp_vac = mode.isp_at(0.0)
    if isp_vac <= 0:
        return mode.max_thrust_kn
    return mode.max_thrust_kn * (isp_p / isp_vac)


def _twr_pressure_for_env(env: Environment) -> float:
    """Pressure to use for the TWR check.

    For launch (atm_to_vac), the binding constraint is "can this lift off the
    pad" — i.e., sea level. For atm-only stages, also sea level. For vac,
    vacuum. Mirrors how KSP/KER compute SLT.
    """
    return 1.0 if env in ("atm", "atm_to_vac") else 0.0


def _engine_fuel_and_dry(engine: Engine, mode: EngineMode, count: int, densities: dict[str, float]) -> tuple[float, float]:
    """Per-engine-group: (fuel mass, dry mass) including SRB built-in fuel."""
    dry = count * engine.mass_t
    srb_fuel = count * sum(amount * densities.get(r, 0.0) for r, amount in engine.builtin_fuel.items())
    return srb_fuel, dry


def _tank_fuel(tanks_resolved: list[tuple[TankGroup, Tank]], densities: dict[str, float], consumed: set[str]) -> float:
    """Sum of resources the engine actually consumes (drives the dV calc)."""
    out = 0.0
    for g, t in tanks_resolved:
        for r, amount in t.capacities.items():
            if r in consumed:
                out += g.count * amount * densities.get(r, 0.0)
    return out


def _tank_inert_mass(
    tanks_resolved: list[tuple[TankGroup, Tank]],
    densities: dict[str, float],
    consumed: set[str],
    drain_unused: bool = False,
) -> float:
    """Tank dry mass + any resources the engines DON'T consume.

    Critical for LF-only engines (Nerv) on stock LFO tanks: the Oxidizer
    can't be burned but stays in the tank as dead weight if the user didn't
    drain it pre-launch. Treating it as part of the inert mass makes
    Tsiolkovsky give the actual flown ΔV (matching MechJeb / KER).

    When `drain_unused=True`, unused resources contribute zero mass — the
    user is telling the tool they'll drain them in the editor before launch,
    which is standard practice for Nerv-powered upper stages on LFO tanks.
    """
    out = 0.0
    for g, t in tanks_resolved:
        out += g.count * t.dry_mass_t
        if drain_unused:
            continue
        for r, amount in t.capacities.items():
            if r not in consumed:
                out += g.count * amount * densities.get(r, 0.0)
    return out


def evaluate_stage(spec: StageInput, catalog: PartCatalog) -> StageEvaluation:
    """Compute the full stat sheet for one stage.

    Three configurations:
      A. Center engines only, no boosters → classic Tsiolkovsky.
      B. Center engines + asparagus booster pairs → segment-wise dV with
         drop events (one per pair jettison plus a final center-only burn).
      C. (Non-asparagus radial) → not implemented in v1; flagged.
    """
    warnings: list[str] = []
    densities = catalog.densities

    # --- Resolve catalog parts ---------------------------------------------
    center_engines: list[tuple[EngineGroup, Engine, EngineMode]] = []
    for g in spec.engines:
        e = _resolve_engine(catalog, g.engine_part_id)
        m = _select_mode(e, g.mode_id)
        center_engines.append((g, e, m))
    if not center_engines:
        raise ValueError("Stage must have at least one engine")

    center_tanks: list[tuple[TankGroup, Tank]] = []
    for g in spec.tanks:
        t = _resolve_tank(catalog, g.tank_part_id)
        center_tanks.append((g, t))

    # Resolve booster pairs. Each booster instance may also carry a radial
    # cluster of surface-attached engines on its own tank stack.
    booster_resolved: list[tuple[
        BoosterPair, Engine, EngineMode, list[tuple[TankGroup, Tank]],
        Engine | None, EngineMode | None,
    ]] = []
    for bp in spec.boosters:
        e = _resolve_engine(catalog, bp.engine_part_id)
        m = _select_mode(e, bp.mode_id)
        bp_tanks: list[tuple[TankGroup, Tank]] = []
        for g in bp.tanks:
            t = _resolve_tank(catalog, g.tank_part_id)
            bp_tanks.append((g, t))
        # Optional radial cluster on each booster instance.
        radial_e: Engine | None = None
        radial_m: EngineMode | None = None
        if bp.radial_engine_part_id and bp.radial_count > 0:
            radial_e = _resolve_engine(catalog, bp.radial_engine_part_id)
            radial_m = _select_mode(radial_e, bp.radial_mode_id)
        booster_resolved.append((bp, e, m, bp_tanks, radial_e, radial_m))

    # Air-breathing engines aren't supported in v1.
    all_modes = (
        [m for _, _, m in center_engines]
        + [m for _, _, m, _, _, _ in booster_resolved]
        + [rm for _, _, _, _, _, rm in booster_resolved if rm is not None]
    )
    if any(m.is_air_breathing for m in all_modes):
        warnings.append("Air-breathing engines aren't supported in v1; results unreliable.")

    consumed = _compatible_fuel_resources(all_modes)

    # --- Mass accounting ---------------------------------------------------
    # Center stack: engines (dry) + tanks (dry) + tanks (fuel) + SRB built-in fuel.
    center_engine_dry = sum(_engine_fuel_and_dry(e, m, g.count, densities)[1] for g, e, m in center_engines)
    center_srb_fuel = sum(_engine_fuel_and_dry(e, m, g.count, densities)[0] for g, e, m in center_engines)
    # NOTE: Plate mass is the caller's responsibility — the new flow passes
    # the user-picked plate's mass via `payload_t` (since plate is part of
    # the inter-stage hardware between this stage's engines and the payload
    # above). No auto-plate logic here.
    center_tank_dry = _tank_inert_mass(center_tanks, densities, consumed, spec.drain_unused_resources)
    center_tank_fuel = _tank_fuel(center_tanks, densities, consumed)
    center_dry = center_engine_dry + center_tank_dry         # excluding fuel
    center_fuel = center_srb_fuel + center_tank_fuel         # all center fuel

    # Per-pair dry & fuel (one pair = `group_size` boosters; each booster may
    # itself carry a radial cluster of smaller engines on its own tank).
    pair_specs: list[tuple[BoosterPair, float, float, float, float]] = []
    # (pair, pair_dry, pair_fuel, pair_thrust, pair_isp_eff)
    for bp, e, m, bp_tanks, radial_e, radial_m in booster_resolved:
        per_booster_engine_fuel, per_booster_engine_dry = _engine_fuel_and_dry(e, m, 1, densities)
        per_booster_tank_dry = _tank_inert_mass(bp_tanks, densities, consumed, spec.drain_unused_resources)
        per_booster_tank_fuel = _tank_fuel(bp_tanks, densities, consumed)
        # Optional booster-side radial cluster: N more engines per booster
        # instance, sharing the booster's tanks.
        per_booster_radial_dry = 0.0
        per_booster_radial_thrust_vac = 0.0
        per_booster_radial_isp = 0.0
        if radial_e is not None and radial_m is not None and bp.radial_count > 0:
            r_fuel, r_dry = _engine_fuel_and_dry(radial_e, radial_m, bp.radial_count, densities)
            per_booster_radial_dry = r_dry
            per_booster_engine_fuel += r_fuel  # SRB-style built-in fuel, if any
            per_booster_radial_thrust_vac = bp.radial_count * radial_m.max_thrust_kn
            per_booster_radial_isp = _isp_at_env(radial_m, spec.environment)
        # `group_size` boosters per group (2=pair, 3=trio, etc.).
        gs = bp.group_size
        pair_dry = gs * (per_booster_engine_dry + per_booster_radial_dry + per_booster_tank_dry)
        pair_fuel = gs * (per_booster_engine_fuel + per_booster_tank_fuel)
        per_booster_thrust = m.max_thrust_kn + per_booster_radial_thrust_vac
        pair_thrust = gs * per_booster_thrust
        # Thrust-weighted Isp across the booster's own engines (bottom + cluster).
        bottom_isp = _isp_at_env(m, spec.environment)
        if per_booster_radial_thrust_vac > 0 and per_booster_radial_isp > 0 and bottom_isp > 0:
            inv = (m.max_thrust_kn / bottom_isp) + (per_booster_radial_thrust_vac / per_booster_radial_isp)
            pair_isp = per_booster_thrust / inv if inv > 0 else 0.0
        else:
            pair_isp = bottom_isp
        pair_specs.append((bp, pair_dry, pair_fuel, pair_thrust, pair_isp))

    boosters_total_dry = sum(bp.pair_count * d for bp, d, _, _, _ in pair_specs)
    boosters_total_fuel = sum(bp.pair_count * f for bp, _, f, _, _ in pair_specs)

    fuel_mass = center_fuel + boosters_total_fuel
    dry_mass = center_dry + boosters_total_dry
    wet_mass = dry_mass + fuel_mass + spec.payload_t

    if fuel_mass <= 0:
        warnings.append("No usable fuel in this stage.")

    # --- Thrust + Isp at ignition ------------------------------------------
    # `center_thrust` here is at vacuum — used as the dV-integration thrust
    # since dV is dominated by Isp. For TWR (which is the lift-off check),
    # we recompute thrust at sea level for atm/atm_to_vac stages below.
    center_thrust = sum(g.count * m.max_thrust_kn for g, _, m in center_engines)
    center_isp = (
        center_thrust / sum(g.count * m.max_thrust_kn / _isp_at_env(m, spec.environment)
                             for g, _, m in center_engines if _isp_at_env(m, spec.environment) > 0)
        if center_thrust > 0 else 0.0
    )
    boosters_thrust_total = sum(bp.pair_count * t for bp, _, _, t, _ in pair_specs)

    total_thrust = center_thrust + boosters_thrust_total
    if total_thrust <= 0:
        raise ValueError("Total thrust is zero")

    # Compute ignition-effective Isp (thrust-weighted across all firing engines).
    inv = 0.0
    if center_isp > 0:
        inv += center_thrust / center_isp
    for bp, _, _, t, isp in pair_specs:
        if isp > 0:
            inv += bp.pair_count * t / isp
    isp_ignition = total_thrust / inv if inv > 0 else 0.0

    # TWR-specific thrust: scaled to atmospheric pressure for atm/atm_to_vac.
    twr_pressure = _twr_pressure_for_env(spec.environment)
    center_thrust_for_twr = sum(
        g.count * _thrust_at_pressure(m, twr_pressure)
        for g, _, m in center_engines
    )
    booster_thrust_for_twr = 0.0
    for bp, _e, m, _bt, radial_e, radial_m in booster_resolved:
        per_booster = _thrust_at_pressure(m, twr_pressure)
        if radial_m is not None and bp.radial_count > 0:
            per_booster += bp.radial_count * _thrust_at_pressure(radial_m, twr_pressure)
        booster_thrust_for_twr += bp.pair_count * bp.group_size * per_booster
    total_thrust_for_twr = center_thrust_for_twr + booster_thrust_for_twr

    # --- ΔV calculation ----------------------------------------------------
    # Case A: no boosters → simple Tsiolkovsky.
    end_mass_simple = dry_mass + spec.payload_t
    if not booster_resolved:
        dv = isp_ignition * G0 * math.log(wet_mass / end_mass_simple) if (fuel_mass > 0 and end_mass_simple > 0) else 0.0
        total_mdot = total_thrust * 1000.0 / (isp_ignition * G0) if isp_ignition > 0 else 0.0
        burn_time = (fuel_mass * 1000.0 / total_mdot) if total_mdot > 0 else 0.0
    else:
        # Case B: stage has boosters. Two physics paths depending on booster type:
        #
        #   B1. LFO crossfeed asparagus — outer pair's tanks feed center engine
        #       and all inner-pair engines. Outer pair drops when its tanks
        #       empty. Repeat inward. Center burns its own fuel last.
        #
        #   B2. SRB parallel staging — solid fuel can't be cross-fed (sealed
        #       casing). All SRB pairs light at t=0, burn their OWN fuel
        #       simultaneously, drop together. Center burns its own LFO during
        #       the SRB burn AND continues alone after the drop.
        #
        # Per-pair mode: SRB if engine_kind == 'SolidBooster' AND no LFO tanks
        # attached to the booster (an LFO engine on the booster opts back into
        # crossfeed). We split pair_specs into two groups and handle each.
        dv = 0.0
        burn_time = 0.0

        srb_phases: list[tuple[float, float, float, float]] = []  # (pair_dry, pair_fuel, pair_thrust, pair_isp)
        lfo_phases: list[tuple[float, float, float, float]] = []
        for (bp, d, f, t, isp), (_, e, m, bp_tanks, _re, _rm) in zip(pair_specs, booster_resolved):
            is_srb = m.engine_kind == "SolidBooster" and not bp_tanks
            target = srb_phases if is_srb else lfo_phases
            for _ in range(bp.pair_count):
                target.append((d, f, t, isp))

        m_current = wet_mass

        # --- B2 first: SRB parallel-stage burn ---
        if srb_phases:
            srb_total_fuel = sum(f for _, f, _, _ in srb_phases)
            srb_total_thrust = sum(t for _, _, t, _ in srb_phases)
            srb_total_dry = sum(d for d, _, _, _ in srb_phases)
            # Ignite-thrust-weighted Isp across center + all SRBs + all LFO boosters.
            inv = (center_thrust / center_isp) if center_isp > 0 else 0.0
            for _, _, tt, ii in srb_phases:
                if ii > 0:
                    inv += tt / ii
            for _, _, tt, ii in lfo_phases:
                if ii > 0:
                    inv += tt / ii
            phase_thrust = center_thrust + srb_total_thrust + sum(t for _, _, t, _ in lfo_phases)
            phase_isp = phase_thrust / inv if inv > 0 else 0.0
            # SRBs all empty in lockstep. During the SRB burn, the center engine
            # AND any LFO boosters consume their fuel proportional to their mdot.
            srb_burn_time_s = (srb_total_fuel * 1000.0 / (srb_total_thrust * 1000.0 / (
                # average SRB Isp (weighted by thrust)
                srb_total_thrust / sum(tt / ii for _, _, tt, ii in srb_phases if ii > 0)
                if any(ii > 0 for _, _, _, ii in srb_phases) else 1
            ) / G0)) if srb_total_thrust > 0 else 0.0
            # Total mass burned during SRB phase = SRB fuel + (center+LFO mdot × t).
            non_srb_mdot_kg_s = 0.0
            if center_isp > 0:
                non_srb_mdot_kg_s += center_thrust * 1000.0 / (center_isp * G0)
            for _, _, tt, ii in lfo_phases:
                if ii > 0:
                    non_srb_mdot_kg_s += tt * 1000.0 / (ii * G0)
            non_srb_fuel_burned = non_srb_mdot_kg_s * srb_burn_time_s / 1000.0  # tons
            # Cap by available non-SRB fuel.
            non_srb_available = center_fuel + sum(f for _, f, _, _ in lfo_phases)
            non_srb_fuel_burned = min(non_srb_fuel_burned, non_srb_available)
            phase_mass_burned = srb_total_fuel + non_srb_fuel_burned
            m_after = max(1e-6, m_current - phase_mass_burned)
            if phase_isp > 0 and m_current > m_after:
                dv += phase_isp * G0 * math.log(m_current / m_after)
                burn_time += srb_burn_time_s
            m_current = m_after - srb_total_dry  # drop all SRBs
            # Reduce remaining center/LFO fuel by what was burned during SRB phase.
            # Apportion proportionally to mdot.
            if non_srb_mdot_kg_s > 0 and non_srb_fuel_burned > 0:
                center_share = (
                    (center_thrust * 1000.0 / (center_isp * G0)) / non_srb_mdot_kg_s
                    if center_isp > 0 else 0.0
                )
                center_burned_in_srb_phase = non_srb_fuel_burned * center_share
                center_fuel = max(0.0, center_fuel - center_burned_in_srb_phase)
                # Reduce each LFO pair's fuel similarly.
                lfo_burned = non_srb_fuel_burned - center_burned_in_srb_phase
                lfo_total_thrust_local = sum(tt for _, _, tt, _ in lfo_phases)
                if lfo_total_thrust_local > 0 and lfo_burned > 0:
                    new_lfo: list[tuple[float, float, float, float]] = []
                    for d, f, t, isp in lfo_phases:
                        share = t / lfo_total_thrust_local
                        consumed_here = lfo_burned * share
                        new_lfo.append((d, max(0.0, f - consumed_here), t, isp))
                    lfo_phases = new_lfo

        # --- B1: LFO crossfeed asparagus on remaining pairs ---
        active = list(lfo_phases)  # outer pair = last
        while active:
            outer_dry, outer_fuel, _, _ = active[-1]
            phase_thrust = center_thrust + sum(t for _, _, t, _ in active)
            inv_p = (center_thrust / center_isp) if center_isp > 0 else 0.0
            for _, _, tt, ii in active:
                if ii > 0:
                    inv_p += tt / ii
            isp_p = phase_thrust / inv_p if inv_p > 0 else 0.0
            if outer_fuel > 0 and m_current > outer_fuel and isp_p > 0:
                m_after = m_current - outer_fuel
                dv += isp_p * G0 * math.log(m_current / m_after)
                mdot = phase_thrust * 1000.0 / (isp_p * G0)
                if mdot > 0:
                    burn_time += outer_fuel * 1000.0 / mdot
                m_current = m_after
            m_current -= outer_dry
            active.pop()

        # Final phase: center alone burns its remaining fuel.
        m_after_center = m_current - center_fuel
        if center_fuel > 0 and m_after_center > 0 and center_isp > 0:
            dv += center_isp * G0 * math.log(m_current / m_after_center)
            mdot = center_thrust * 1000.0 / (center_isp * G0)
            if mdot > 0:
                burn_time += center_fuel * 1000.0 / mdot

    # --- TWR ---------------------------------------------------------------
    # Use atmospheric thrust for atm/atm_to_vac (matches KER's SLT). Burnout
    # TWR uses vacuum thrust because by burnout the rocket is at altitude.
    g_local = gravity(spec.body)
    twr_ign = (total_thrust_for_twr * 1000.0) / (wet_mass * 1000.0 * g_local) if wet_mass > 0 else 0.0
    # Burnout TWR (everything dropped, just center engine + payload + center dry).
    end_mass_burnout = center_dry + spec.payload_t
    twr_burn = (center_thrust * 1000.0) / (end_mass_burnout * 1000.0 * g_local) if end_mass_burnout > 0 else 0.0
    if not booster_resolved:
        twr_burn = (total_thrust * 1000.0) / (end_mass_simple * 1000.0 * g_local) if end_mass_simple > 0 else 0.0

    if spec.twr_min > 0 and twr_ign < spec.twr_min:
        warnings.append(
            f"TWR at ignition ({twr_ign:.2f}) is below the minimum ({spec.twr_min:.2f}) for {spec.body}."
        )

    # Each booster instance contributes its bottom engine + tanks + optional
    # radial cluster of smaller engines. group_size * pair_count gives the
    # total number of booster instances.
    booster_cost = 0.0
    for bp, e, _m, bp_tanks, radial_e, _rm in booster_resolved:
        instances = bp.group_size * bp.pair_count
        per_instance = e.cost + sum(g.count * t.cost for g, t in bp_tanks)
        if radial_e is not None and bp.radial_count > 0:
            per_instance += bp.radial_count * radial_e.cost
        booster_cost += instances * per_instance
    cost = (
        sum(g.count * e.cost for g, e, _ in center_engines)
        + sum(g.count * t.cost for g, t in center_tanks)
        + booster_cost
    )

    # --- Dimensions / stack rendering --------------------------------------
    # Derive top/bottom diameters and length directly from the spec's parts so
    # /api/evaluate produces honest dimensions without an external top_diam.
    # The bottom of the rocket = the bottom-mounted engine's caliber. The top
    # is the first tank's diameter (or the adapter's wider profile if the
    # topmost tank is an adapter); falling back to engine caliber when the
    # stage has no tanks (rare — SRB-only).
    primary_bottom_engine = next(
        (e for _, e, _ in center_engines if diameter_for_part(e.bulkhead_profiles) > 0),
        center_engines[0][1],
    )
    bottom_diameter_m = diameter_for_part(primary_bottom_engine.bulkhead_profiles)

    stack: list[StackElementKind] = []
    total_length_m = 0.0
    seen_diams: list[float] = []
    if bottom_diameter_m > 0:
        seen_diams.append(bottom_diameter_m)

    # Top of stack = the topmost (first) tank's diameter, with adapter-aware
    # logic so an adapter sitting at top reports its WIDER profile as the top.
    top_diameter_m = bottom_diameter_m
    if center_tanks:
        first_tank = center_tanks[0][1]
        first_diam = diameter_for_part(first_tank.bulkhead_profiles)
        if first_tank.is_adapter:
            adapter_profiles = [
                diameter_for_profile(p)
                for p in first_tank.bulkhead_profiles
                if diameter_for_profile(p) > 0
            ]
            if adapter_profiles:
                first_diam = max(adapter_profiles)
        if first_diam > 0:
            top_diameter_m = first_diam

    # Build the stack list (top→bottom): payload, tanks (in spec order), engine.
    stack.append(StackElementKind(
        kind="payload", title="Payload", count=1,
        diameter_m=top_diameter_m, length_m=0.0,
    ))
    for tg, t in center_tanks:
        d = diameter_for_part(t.bulkhead_profiles)
        kind = "adapter" if t.is_adapter else "tank"
        stack.append(StackElementKind(
            kind=kind, title=t.title, count=tg.count,
            part_id=t.part_id, diameter_m=d, length_m=t.length_m,
        ))
        total_length_m += tg.count * t.length_m
        if d > 0:
            seen_diams.append(d)
    # Each engine group contributes its share of length. For multi-engine
    # bottom plates we'd add the plate's length; we don't model that yet, so
    # multi-engine groups just add the engines' own lengths summed.
    for g, e, _ in center_engines:
        stack.append(StackElementKind(
            kind="engine", title=e.title, count=g.count,
            part_id=e.part_id, diameter_m=diameter_for_part(e.bulkhead_profiles),
            length_m=e.length_m,
        ))
        total_length_m += g.count * e.length_m

    widest_diam = max((d for d in seen_diams if d > 0), default=0.0)
    aspect_ratio = total_length_m / widest_diam if widest_diam > 0 else 0.0

    return StageEvaluation(
        name=spec.name,
        payload_t=spec.payload_t,
        dry_mass_t=dry_mass,
        wet_mass_t=wet_mass,
        fuel_mass_t=fuel_mass,
        total_thrust_kn=total_thrust,
        isp_eff_s=isp_ignition,
        dv_m_s=dv,
        twr_at_ignition=twr_ign,
        twr_at_burnout=twr_burn,
        burn_time_s=burn_time,
        cost=cost,
        length_m=total_length_m,
        top_diameter_m=top_diameter_m,
        bottom_diameter_m=bottom_diameter_m,
        aspect_ratio=aspect_ratio,
        stack=stack,
        warnings=warnings,
    )
