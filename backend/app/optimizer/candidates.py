"""Per-stage candidate generation.

Given a stage's requirements (payload, dV, TWR, environment, body) and a
filter of allowed engines/tanks, produce a ranked list of (engine, count,
tank, count) candidates. Each candidate is fully evaluated (real ΔV, TWR)
so the user sees what they're picking, not a theoretical fit.

Algorithm:
  1. Filter engines: drop air-breathing (v1), drop those not in allowed set.
  2. For each engine, for engine_count in {1, 2, 3, 4, 6, 8}:
       a. Closed-form solve required fuel mass via Tsiolkovsky:
            m_fuel = (m_p + n·m_engine) · (e^(dV/(Isp·g₀)) − 1)
       b. Snap to a tank combination (greedy: largest allowed tank ≤ remaining,
          repeat) for each compatible tank size.
       c. Evaluate the snapped stage exactly. Discard if TWR < min or dV < req.
  3. Score with the chosen objective; keep top-K.
  4. SRB candidates: also try each allowed SRB at counts {1, 2, 3, 4, 6, 8}
     (no separate tank).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from app.models.part import Engine, EngineMode, PartCatalog, Tank
from app.models.stage import (
    BoosterPair,
    EngineGroup,
    StackElementKind,
    StageEvaluation,
    StageInput,
    TankGroup,
)
from app.physics.bodies import G0
from app.physics.calibers import diameter_for_part, diameter_for_profile
from app.physics.stage_eval import _pressure_for_env, evaluate_stage


@dataclass(frozen=True)
class StageRequirements:
    payload_t: float
    dv_required: float
    twr_min: float
    environment: str  # 'atm' | 'vac' | 'atm_to_vac'
    body: str = "kerbin"
    # If True, throttle-locked engines (SRBs) are excluded — they can't be
    # used for landing, docking, or other maneuvers needing fine control.
    forbid_throttle_locked: bool = False
    # The diameter (m) the stage's TOP attach point must match. The candidate
    # generator picks engines whose own caliber matches, OR inserts an
    # adapter tank that bridges top_caliber → engine_caliber.
    # 0 means no constraint (legacy behaviour).
    top_caliber_m: float = 0.0
    # If True, this stage covers a landing leg — wide-and-short designs are
    # preferred; aspect ratio (length/diameter) > 6 is hard-rejected.
    is_landing: bool = False
    # If True, also generate asparagus-radial-booster variants (most useful
    # for launch stages). Adds ~5x more candidates per stage but lets the
    # optimizer find configurations like "1× Mainsail + 6× Thumper asparagus".
    allow_asparagus: bool = False


@dataclass
class Candidate:
    """One concrete (engine, count, tank, count) design and its evaluated stats."""

    spec: StageInput
    evaluation: StageEvaluation
    score: float


def _select_mode(engine: Engine) -> EngineMode:
    """Pick the mode the optimizer should use for this engine.

    For multi-mode engines (RAPIER), prefer the non-air-breathing mode.
    Air-breathing modes are skipped entirely upstream.
    """
    for m in engine.modes:
        if not m.is_air_breathing:
            return m
    return engine.modes[0]


def _engine_is_usable(engine: Engine, env: str) -> bool:
    """Filter rules:

    - Skip engines whose only mode is air-breathing (jets) — v1 doesn't model
      jet ascents.
    - Skip electric (ion) engines for atm legs (their thrust is so low they
      can't fight even Eve's gravity, and at sea level there's no point).
    - Allow everything else; the TWR check culls infeasible designs.
    """
    mode = _select_mode(engine)
    if mode.is_air_breathing:
        return False
    if mode.engine_kind == "Electric" and env in ("atm", "atm_to_vac"):
        return False
    return True


def _isp_at_env(mode: EngineMode, env: str) -> float:
    if env == "atm_to_vac":
        return 0.7 * mode.isp_at(1.0) + 0.3 * mode.isp_at(0.0)
    return mode.isp_at(_pressure_for_env(env))


def _required_fuel_mass(
    payload_plus_dry_t: float, isp_eff: float, dv: float
) -> float:
    """Solve Tsiolkovsky for required fuel mass."""
    if isp_eff <= 0 or dv <= 0:
        return 0.0
    ratio = math.exp(dv / (isp_eff * G0))
    return payload_plus_dry_t * (ratio - 1)


def _engine_compatible_resources(mode: EngineMode) -> set[str]:
    """Tank-side resources this engine consumes.

    IntakeAir comes from the atmosphere. ElectricCharge comes from solar
    panels / batteries (not what we'd call a 'fuel tank'). Both are excluded
    from the tank-matching set so an ion engine matches Xenon tanks (ignoring
    its EC propellant) and a jet matches LF-only fuselages (ignoring IntakeAir).
    """
    return {
        p.name for p in mode.propellants
        if p.name not in ("IntakeAir", "ElectricCharge")
    }


def _tank_supplies(tank: Tank, needed: set[str]) -> bool:
    """True only if the tank supplies EVERY needed resource.

    For an LFO engine (needs both LiquidFuel and Oxidizer), this rejects
    LF-only spaceplane fuselages — the extra LF would be stranded since
    there's no proportional Ox to burn it with.
    """
    if not needed:
        return True
    return all(r in tank.capacities and tank.capacities[r] > 0 for r in needed)


def _tank_fuel_mass(tank: Tank, densities: dict[str, float], wanted: set[str]) -> float:
    """Mass (tons) of usable fuel in this tank (only counting wanted resources)."""
    return sum(
        amount * densities.get(r, 0.0)
        for r, amount in tank.capacities.items()
        if r in wanted
    )


def _single_type_pack(
    fuel_target_t: float, tank: Tank, fuel_per: float
) -> list[tuple[Tank, int]] | None:
    """Pack the smallest count of `tank` that meets the fuel target."""
    if fuel_per <= 0 or fuel_target_t <= 0:
        return None
    n = max(1, math.ceil(fuel_target_t / fuel_per))
    return [(tank, n)]


def _greedy_largest_first(
    fuel_target_t: float,
    sized_desc: list[tuple[float, Tank]],
) -> list[tuple[Tank, int]] | None:
    """Coin-change greedy: use as many of the largest tank as fit fully, then
    recurse with the remainder on smaller tanks. Adds one of the smallest tank
    to cover any leftover. Same wet mass as a uniform single-type pack (because
    stock LFO tanks share the 1/9 dry/wet ratio) but minimum part count.

    For target 7.5t with [800,400,200,100] available, returns
    [1× FL-T800, 1× FL-T400, 1× FL-T200, 1× FL-T100] (4 parts, exact)
    rather than [15× FL-T100] (15 parts).
    """
    if fuel_target_t <= 0 or not sized_desc:
        return None
    counts: dict[str, int] = {}
    by_id: dict[str, Tank] = {}
    remaining = fuel_target_t
    for fuel, tank in sized_desc:
        if fuel <= 0:
            continue
        n = int(remaining // fuel)
        if n > 0:
            counts[tank.part_id] = counts.get(tank.part_id, 0) + n
            by_id[tank.part_id] = tank
            remaining -= n * fuel
    # Cover any leftover with one of the smallest tank.
    if remaining > 1e-6:
        smallest_fuel, smallest_tank = sized_desc[-1]
        if smallest_fuel > 0:
            counts[smallest_tank.part_id] = counts.get(smallest_tank.part_id, 0) + 1
            by_id[smallest_tank.part_id] = smallest_tank
    if not counts:
        return None
    return [(by_id[pid], n) for pid, n in counts.items()]


def _mixed_pack(
    fuel_target_t: float,
    primary: Tank,
    primary_fuel: float,
    smaller_tanks: list[tuple[float, Tank]],
) -> list[tuple[Tank, int]] | None:
    """Use as many `primary` as fit *under* the target, then top off with a
    smaller tank — adding ENOUGH copies of the top-up tank to actually meet
    the target. Avoids the over-by-one-primary bloat AND avoids returning
    a pack that's under the target."""
    if primary_fuel <= 0 or fuel_target_t <= 0:
        return None
    n_primary = int(fuel_target_t // primary_fuel)
    if n_primary == 0:
        return None
    remaining = fuel_target_t - n_primary * primary_fuel
    counts: dict[str, int] = {primary.part_id: n_primary}
    by_id: dict[str, Tank] = {primary.part_id: primary}

    if remaining > 0 and smaller_tanks:
        # Pick the smallest single-unit top-up that covers the remainder; if
        # none does, use the LARGEST smaller tank with as many copies as
        # needed to actually cover the gap.
        single_unit: tuple[float, Tank] | None = None
        for fuel, t in reversed(smaller_tanks):  # ASC by fuel
            if fuel >= remaining:
                single_unit = (fuel, t)
                break
        if single_unit is not None:
            t = single_unit[1]
            counts[t.part_id] = counts.get(t.part_id, 0) + 1
            by_id[t.part_id] = t
        else:
            # No single-unit topup covers the gap; use the largest smaller
            # tank with enough copies.
            largest_smaller_fuel, largest_smaller = smaller_tanks[0]
            n_topup = max(1, math.ceil(remaining / largest_smaller_fuel))
            counts[largest_smaller.part_id] = counts.get(largest_smaller.part_id, 0) + n_topup
            by_id[largest_smaller.part_id] = largest_smaller
    elif remaining > 0:
        # No smaller tanks at all — escalate primary count.
        counts[primary.part_id] += 1

    return [(by_id[pid], n) for pid, n in counts.items() if n > 0]


def _adjust_pack_for_target(
    pack: list[tuple[Tank, int]],
    fuel_target_t: float,
    densities: dict[str, float],
    wanted: set[str],
) -> list[tuple[Tank, int]] | None:
    """Bump counts in `pack` to meet `fuel_target_t` without changing which
    tank types are used. Preserves pack diversity through fixed-point
    iteration in the candidate generator. Always adds to the SMALLEST tank
    type in the pack to minimize overshoot."""
    if not pack:
        return None
    fuels = [(_tank_fuel_mass(t, densities, wanted), t, c) for t, c in pack]
    current_fuel = sum(f * c for f, _, c in fuels)
    if current_fuel >= fuel_target_t:
        return pack
    smallest_idx = min(range(len(fuels)), key=lambda i: fuels[i][0])
    if fuels[smallest_idx][0] <= 0:
        return pack
    extra_needed = fuel_target_t - current_fuel
    extra_count = math.ceil(extra_needed / fuels[smallest_idx][0])
    return [
        (t, c + (extra_count if i == smallest_idx else 0))
        for i, (_, t, c) in enumerate(fuels)
    ]


def _candidate_tank_packs(
    fuel_target_t: float,
    tanks: list[Tank],
    densities: dict[str, float],
    wanted: set[str],
    max_packs: int = 6,
) -> list[list[tuple[Tank, int]]]:
    """Generate up to `max_packs` distinct tank packings near the fuel target.

    Primary strategy is **greedy-largest-first** (the coin-change algorithm):
    use as many of the largest tank as fit, recurse with the remainder on
    smaller tanks. For stock LFO tanks (uniform 1/9 dry/wet ratio), this
    produces the SAME wet mass as a single-type pack with WAY fewer parts.

    We also include single-type packs for the smallest few tank types as
    diversity options for users who prefer visual uniformity.
    """
    if fuel_target_t <= 0:
        return [[]]
    sized_asc = sorted(
        ((_tank_fuel_mass(t, densities, wanted), t) for t in tanks if _tank_supplies(t, wanted)),
        key=lambda x: x[0],
    )
    sized_asc = [(f, t) for f, t in sized_asc if f > 0]
    if not sized_asc:
        return []
    sized_desc = list(reversed(sized_asc))

    proposals: list[list[tuple[Tank, int]]] = []

    # Primary: greedy-largest-first pack (the optimum-by-part-count solution).
    primary_pack = _greedy_largest_first(fuel_target_t, sized_desc)
    if primary_pack is not None:
        proposals.append(primary_pack)

    # Greedy variants restricted to a sub-range of tank sizes — gives the user
    # alternatives that avoid the very biggest tanks (sometimes preferred when
    # the biggest tank is structurally awkward, e.g., 5m on a 1.25m payload
    # transition).
    for skip_top in (1, 2):
        if len(sized_desc) > skip_top:
            sub_pack = _greedy_largest_first(fuel_target_t, sized_desc[skip_top:])
            if sub_pack is not None:
                proposals.append(sub_pack)

    # Single-type packs — useful as a visual-uniformity alternative for the
    # SMALLEST tanks (where part count won't explode too badly).
    for fuel, t in sized_asc[:3]:
        pack = _single_type_pack(fuel_target_t, t, fuel)
        if pack is not None:
            proposals.append(pack)

    # Sort by overshoot (closer to target = better), dedupe, take max_packs.
    def total_fuel(pack):
        return sum(c * _tank_fuel_mass(t, densities, wanted) for t, c in pack)

    proposals.sort(key=lambda p: abs(total_fuel(p) - fuel_target_t))

    seen_keys: set[tuple[tuple[str, int], ...]] = set()
    out: list[list[tuple[Tank, int]]] = []
    for p in proposals:
        key = tuple(sorted((t.part_id, n) for t, n in p))
        if key in seen_keys:
            continue
        seen_keys.add(key)
        out.append(p)
        if len(out) >= max_packs:
            break
    return out


# Center-stack engine count: always 1 in v1. Real-game multi-engine clusters
# require specific plate parts (Engine Cluster Adapter, Mammoth, Twin-Boar,
# etc.) we don't yet model. If a single engine isn't enough thrust, the
# optimizer adds radial boosters via the asparagus path — that's how KSP
# players actually solve high-thrust problems.
ENGINE_COUNTS = (1,)


def _objective_score(
    eval_: StageEvaluation,
    req: StageRequirements,
    weights: dict[str, float],
) -> float:
    """Lower is better. Combines mass + cost + part count."""
    w_mass = weights.get("mass", 1.0)
    w_cost = weights.get("cost", 0.02)  # ~ 50t : 1000 funds equivalence
    w_parts = weights.get("parts", 0.5)
    parts = sum(g.count for g in eval_.warnings and []) + 0  # placeholder
    # Safer count: use the spec parts.
    return (
        w_mass * eval_.wet_mass_t
        + w_cost * eval_.cost
        + w_parts * 0  # filled in by caller using spec
    )


def _count_parts(spec: StageInput) -> int:
    return sum(g.count for g in spec.engines) + sum(g.count for g in spec.tanks)


def generate_candidates(
    req: StageRequirements,
    catalog: PartCatalog,
    *,
    allowed_engines: set[str] | None = None,
    allowed_tanks: set[str] | None = None,
    objective_weights: dict[str, float] | None = None,
    top_k: int = 5,
) -> list[Candidate]:
    """Produce up to `top_k` ranked stage candidates.

    `allowed_engines` / `allowed_tanks`: if None, all parts are eligible.
    `objective_weights`: dict with keys 'mass', 'cost', 'parts'.
    """
    if objective_weights is None:
        # Default: minimize wet mass, with tiny cost/parts tiebreakers so
        # near-equivalent configurations sort sensibly. Hard constraints
        # (dV, TWR, caliber, aspect) are enforced separately.
        objective_weights = {"mass": 1.0, "cost": 0.001, "parts": 0.05}
    eligible_engines = [
        e for e in catalog.engines
        if _engine_is_usable(e, req.environment)
        and (allowed_engines is None or e.part_id in allowed_engines)
        and not (req.forbid_throttle_locked and _select_mode(e).throttle_locked)
    ]
    eligible_tanks = [
        t for t in catalog.tanks
        if allowed_tanks is None or t.part_id in allowed_tanks
    ]

    densities = catalog.densities
    candidates: list[Candidate] = []

    # Precompute the engine's caliber. Engines with no profile or unknown
    # caliber (mods) get diameter 0 — no caliber filtering applies.
    def _engine_diameter(e: Engine) -> float:
        return diameter_for_part(e.bulkhead_profiles)

    # Adapter pool: tanks with multiple stack profiles, indexed by the
    # (small_diam, big_diam) pair they bridge.
    adapters_by_pair: dict[tuple[float, float], list[Tank]] = {}
    for t in eligible_tanks:
        if not t.is_adapter:
            continue
        diams = sorted({diameter_for_profile(p) for p in t.bulkhead_profiles if diameter_for_profile(p) > 0})
        for i in range(len(diams)):
            for j in range(i + 1, len(diams)):
                adapters_by_pair.setdefault((diams[i], diams[j]), []).append(t)

    # Tanks usable for a given engine caliber: same diameter AND not an
    # adapter (adapters are inserted explicitly when caliber transitions).
    def _tanks_for_caliber(diam: float, mode: EngineMode) -> list[Tank]:
        if diam <= 0:
            return [t for t in eligible_tanks if not t.is_adapter and _tank_supplies(t, _engine_compatible_resources(mode))]
        out: list[Tank] = []
        for t in eligible_tanks:
            if t.is_adapter:
                continue
            if diameter_for_part(t.bulkhead_profiles) != diam:
                continue
            if not _tank_supplies(t, _engine_compatible_resources(mode)):
                continue
            out.append(t)
        return out

    for engine in eligible_engines:
        mode = _select_mode(engine)
        isp_eff = _isp_at_env(mode, req.environment)
        wanted = _engine_compatible_resources(mode)
        eng_diam = _engine_diameter(engine)
        top_diam = req.top_caliber_m

        # When caliber matters, an engine without a stack profile (i.e. a
        # purely radial / surface-attach engine like the Twitch) can't be
        # the main stack engine. Skip it; Phase 5 may resurrect it as a
        # radial booster.
        if top_diam > 0 and eng_diam <= 0:
            continue

        # Determine adapter set: same caliber → no adapter; different caliber →
        # need an adapter that bridges (top_diam, eng_diam). If none, skip engine.
        adapter_options: list[Tank | None]
        if top_diam <= 0 or eng_diam <= 0 or eng_diam == top_diam:
            adapter_options = [None]  # no adapter needed
        else:
            pair = (min(top_diam, eng_diam), max(top_diam, eng_diam))
            ads = adapters_by_pair.get(pair, [])
            if not ads:
                continue  # no way to bridge with allowed parts
            adapter_options = list(ads)

        if mode.engine_kind == "SolidBooster":
            # SRBs ship with built-in fuel; just try each count.
            for n in ENGINE_COUNTS:
                # SRB caliber must match top caliber (no adapter slot for an SRB-only stage).
                if top_diam > 0 and eng_diam > 0 and eng_diam != top_diam:
                    continue
                spec = StageInput(
                    name=f"{engine.title} x{n}",
                    engines=[EngineGroup(engine_part_id=engine.part_id, count=n)],
                    tanks=[],
                    payload_t=req.payload_t,
                    environment=req.environment,  # type: ignore[arg-type]
                    body=req.body,
                    twr_min=req.twr_min,
                )
                cand = _try_candidate(spec, req, catalog, objective_weights, top_diam, eng_diam)
                if cand:
                    candidates.append(cand)
            continue

        eng_tanks = _tanks_for_caliber(eng_diam, mode)

        for n in ENGINE_COUNTS:
            engine_dry = n * engine.mass_t
            for adapter in adapter_options:
                # Adapter contributes its own dry + fuel.
                adapter_dry = adapter.dry_mass_t if adapter else 0.0
                adapter_fuel = (
                    _tank_fuel_mass(adapter, densities, wanted) if adapter else 0.0
                )
                payload_plus_dry = req.payload_t + engine_dry + adapter_dry
                effective_target = _required_fuel_mass(payload_plus_dry, isp_eff, req.dv_required)
                # Adapter contributes adapter_fuel; remainder comes from main tanks.
                fuel_target = max(0.0, effective_target - adapter_fuel)

                if not eng_tanks and fuel_target > 0:
                    continue

                packs = _candidate_tank_packs(fuel_target, eng_tanks, densities, wanted)
                if not packs and fuel_target > 0:
                    continue
                if not packs:
                    packs = [[]]

                for initial_pack in packs:
                    # Detect strategy from the initial pack: single-type vs
                    # mixed (greedy). Use that same strategy in FP iteration so
                    # mixed packs stay mixed and single-type packs stay uniform.
                    is_single_type = len(initial_pack) == 1
                    pack = initial_pack
                    ft = fuel_target
                    for _ in range(4):
                        tank_dry = sum(c * t.dry_mass_t for t, c in pack)
                        new_eff = _required_fuel_mass(
                            payload_plus_dry + tank_dry, isp_eff, req.dv_required
                        )
                        new_ft = max(0.0, new_eff - adapter_fuel)
                        if abs(new_ft - ft) < 0.01:
                            break
                        ft = new_ft
                        if is_single_type:
                            # Bump count of the (only) tank type to meet target.
                            adjusted = _adjust_pack_for_target(pack, ft, densities, wanted)
                            if adjusted is None:
                                break
                            pack = adjusted
                        else:
                            # Re-run greedy at new target — gives a clean
                            # minimum-part-count mixed pack.
                            new_packs = _candidate_tank_packs(
                                ft, eng_tanks, densities, wanted, max_packs=1
                            )
                            if not new_packs:
                                break
                            pack = new_packs[0]

                    tank_groups = [TankGroup(tank_part_id=t.part_id, count=c) for t, c in pack]
                    if adapter is not None:
                        # Adapter sits at the top of the stack.
                        tank_groups = [TankGroup(tank_part_id=adapter.part_id, count=1)] + tank_groups

                    spec = StageInput(
                        name=f"{engine.title} x{n}",
                        engines=[EngineGroup(engine_part_id=engine.part_id, count=n)],
                        tanks=tank_groups,
                        payload_t=req.payload_t,
                        environment=req.environment,  # type: ignore[arg-type]
                        body=req.body,
                        twr_min=req.twr_min,
                    )
                    cand = _try_candidate(spec, req, catalog, objective_weights, top_diam, eng_diam, adapter)
                    if cand:
                        candidates.append(cand)

    # --- Asparagus variants (Phase 5) ---------------------------------------
    # Asparagus only beats a pure-stack design when the center engine is
    # SMALLER than what a no-booster build would need: the boosters supply
    # the early-ascent thrust + fuel and drop away. So we seed asparagus
    # candidates from center configurations that *don't* meet dV alone, then
    # let the booster pairs make up the difference.
    if req.allow_asparagus:
        # A booster engine can be:
        #   - An SRB that's surface-attachable (radial-mount directly), with
        #     enough built-in fuel to be a real booster (≥100 SolidFuel).
        #   - Any LFO engine (it sits at the bottom of a radial sub-stack,
        #     attached to the central stage via a decoupler — surface_attachable
        #     of the engine itself doesn't matter).
        booster_engines = [
            e for e in catalog.engines
            if (allowed_engines is None or e.part_id in allowed_engines)
            and not _select_mode(e).is_air_breathing
            and (
                (_select_mode(e).engine_kind == "SolidBooster"
                 and e.surface_attachable
                 and e.builtin_fuel.get("SolidFuel", 0) >= 100)
                or _select_mode(e).engine_kind == "LiquidFuel"
            )
        ]
        # Precompute per-booster "tank attached" choice (largest LFO tank of
        # matching caliber, or none for SRBs).
        booster_choices: list[tuple[Engine, list[TankGroup]]] = []
        for be in booster_engines:
            bm = _select_mode(be)
            if bm.engine_kind == "SolidBooster":
                booster_choices.append((be, []))
                continue
            bdiam = diameter_for_part(be.bulkhead_profiles)
            compat = [
                t for t in eligible_tanks
                if not t.is_adapter
                and diameter_for_part(t.bulkhead_profiles) == bdiam
                and _tank_supplies(t, _engine_compatible_resources(bm))
            ]
            if not compat:
                continue
            largest = max(compat, key=lambda t: _tank_fuel_mass(
                t, densities, _engine_compatible_resources(bm)))
            booster_choices.append((be, [TankGroup(tank_part_id=largest.part_id, count=1)]))

        # For each (center engine, count, partial-dV fraction), build a
        # small base + every booster choice + every pair count.
        for engine in eligible_engines:
            mode = _select_mode(engine)
            if mode.engine_kind == "SolidBooster":
                continue  # SRBs make poor center engines
            isp_eff = _isp_at_env(mode, req.environment)
            wanted = _engine_compatible_resources(mode)
            eng_diam = _engine_diameter(engine)
            top_diam = req.top_caliber_m

            # Caliber filter — same as the no-booster path.
            if top_diam > 0 and eng_diam <= 0:
                continue
            if top_diam > 0 and eng_diam > 0 and eng_diam != top_diam:
                continue  # adapter + asparagus is a v2 combo
            eng_tanks_compat = _tanks_for_caliber(eng_diam, mode)
            if not eng_tanks_compat:
                continue

            for n_center in (1,):  # see ENGINE_COUNTS — center is always 1 in v1
                # Seed: pack center tanks for ~half the required dV (boosters
                # provide the rest via crossfeed).
                center_dry = n_center * engine.mass_t
                partial_dv = req.dv_required * 0.55
                partial_target = _required_fuel_mass(req.payload_t + center_dry, isp_eff, partial_dv)
                packs = _candidate_tank_packs(partial_target, eng_tanks_compat, densities, wanted, max_packs=2)
                if not packs:
                    continue
                for pack in packs:
                    tank_groups = [TankGroup(tank_part_id=t.part_id, count=c) for t, c in pack]
                    for booster_eng, booster_tanks in booster_choices:
                        for n_pairs in (1, 2, 3):
                            spec = StageInput(
                                name=f"{engine.title} x{n_center} + {n_pairs}x pair {booster_eng.title}",
                                engines=[EngineGroup(engine_part_id=engine.part_id, count=n_center)],
                                tanks=tank_groups,
                                boosters=[BoosterPair(
                                    engine_part_id=booster_eng.part_id,
                                    tanks=booster_tanks,
                                    pair_count=n_pairs,
                                    asparagus=True,
                                )],
                                payload_t=req.payload_t,
                                environment=req.environment,  # type: ignore[arg-type]
                                body=req.body,
                                twr_min=req.twr_min,
                            )
                            cand = _try_candidate(
                                spec, req, catalog, objective_weights,
                                top_diam, eng_diam,
                            )
                            if cand:
                                candidates.append(cand)

    # Score, sort, then deduplicate on (engine + booster_signature). Only the
    # best tank arrangement for each engine+booster combo is kept. Two
    # candidates with same engine+boosters but different tank packs would
    # have identical wet mass (LFO tanks all share the 1/9 dry/wet ratio);
    # keeping multiple is just clutter. The user sees diverse engines instead.
    scored = sorted(candidates, key=lambda c: c.score)
    seen: set[tuple] = set()
    deduped: list[Candidate] = []
    for c in scored:
        eg = c.spec.engines[0]
        booster_sig = tuple(sorted(
            (bp.engine_part_id, bp.pair_count) for bp in c.spec.boosters
        ))
        key = (eg.engine_part_id, eg.count, booster_sig)
        if key in seen:
            continue
        seen.add(key)
        deduped.append(c)
        if len(deduped) >= top_k:
            break
    return deduped


def _resolve_engine_for_id(catalog: PartCatalog, part_id: str) -> Engine:
    return next(e for e in catalog.engines if e.part_id == part_id)


# Reject candidates that overshoot dV by more than this. The user explicitly
# wants suggestions close to the requested dV; ~10-20% over is fine, 2x is not.
MAX_DV_OVERSHOOT_RATIO = 1.5

# Aspect-ratio threshold for landing stages: hard reject only. Tippy designs
# are filtered, but otherwise the only objective is minimum wet mass.
LANDING_ASPECT_HARD_REJECT = 6.0


def _annotate_dimensions(
    eval_: StageEvaluation,
    spec: StageInput,
    catalog: PartCatalog,
    top_diam: float,
    eng_diam: float,
    adapter: Tank | None,
) -> None:
    """Fill in length_m, top/bottom_diameter_m, aspect_ratio, and stack on eval_."""
    engine = next(e for e in catalog.engines if e.part_id == spec.engines[0].engine_part_id)
    eg = spec.engines[0]
    # Build the stack top→bottom.
    stack: list[StackElementKind] = [
        StackElementKind(
            kind="payload", title="Payload", count=1, diameter_m=top_diam, length_m=0.0
        )
    ]
    total_len = 0.0
    diams = [top_diam, eng_diam] if eng_diam > 0 else [top_diam]
    for tg in spec.tanks:
        tank = next(t for t in catalog.tanks if t.part_id == tg.tank_part_id)
        kind = "adapter" if tank.is_adapter else "tank"
        d = diameter_for_part(tank.bulkhead_profiles)
        stack.append(
            StackElementKind(
                kind=kind, title=tank.title, count=tg.count,
                part_id=tank.part_id, diameter_m=d, length_m=tank.length_m,
            )
        )
        total_len += tg.count * tank.length_m
        if d > 0:
            diams.append(d)
    stack.append(
        StackElementKind(
            kind="engine", title=engine.title, count=eg.count,
            part_id=engine.part_id, diameter_m=eng_diam, length_m=engine.length_m,
        )
    )
    total_len += eg.count * engine.length_m
    widest = max((d for d in diams if d > 0), default=0.0)
    eval_.length_m = total_len
    eval_.top_diameter_m = top_diam
    eval_.bottom_diameter_m = eng_diam
    eval_.aspect_ratio = total_len / widest if widest > 0 else 0.0
    eval_.stack = stack


def _try_candidate(
    spec: StageInput,
    req: StageRequirements,
    catalog: PartCatalog,
    weights: dict[str, float],
    top_diam: float = 0.0,
    eng_diam: float = 0.0,
    adapter: Tank | None = None,
) -> Candidate | None:
    """Evaluate a candidate against the stage's hard constraints, then score
    it by wet mass (primary). Cost and part count are tiny tiebreakers so
    near-identical-mass candidates are ordered sensibly."""
    try:
        eval_ = evaluate_stage(spec, catalog)
    except (ValueError, KeyError):
        return None

    # Hard constraints: dV target, TWR min, dV overshoot cap.
    if eval_.dv_m_s < req.dv_required * 0.999:
        return None
    if req.twr_min > 0 and eval_.twr_at_ignition < req.twr_min:
        return None
    if eval_.dv_m_s > req.dv_required * MAX_DV_OVERSHOOT_RATIO:
        return None

    # Compute stack + dimensions, then aspect-ratio hard reject for landing.
    _annotate_dimensions(eval_, spec, catalog, top_diam, eng_diam, adapter)
    if req.is_landing and eval_.aspect_ratio > LANDING_ASPECT_HARD_REJECT:
        return None

    # Score: wet mass is primary; cost/parts are tiny tiebreakers (so two
    # configurations with the same mass are ordered by cheaper / fewer parts).
    # This matches the user's mental model: "given constraints met, pick
    # the lightest." Default weights are deliberately mass-dominant.
    w_mass = weights.get("mass", 1.0)
    w_cost = weights.get("cost", 0.001)
    w_parts = weights.get("parts", 0.05)
    score = (
        w_mass * eval_.wet_mass_t
        + w_cost * eval_.cost
        + w_parts * _count_parts(spec)
    )
    return Candidate(spec=spec, evaluation=eval_, score=score)
