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
from app.physics.bodies import G0, gravity
from app.physics.calibers import diameter_for_part, diameter_for_profile
from app.physics.stage_eval import (
    _engine_plate_mass,
    _pressure_for_env,
    _thrust_at_pressure,
    evaluate_stage,
)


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


def _find_adapter_chain(
    adapters_by_pair: dict[tuple[float, float], list[Tank]],
    from_diam: float,
    to_diam: float,
    max_steps: int = 3,
) -> list[Tank] | None:
    """BFS for the shortest adapter chain bridging from_diam → to_diam.

    Returns the chain as a list of Tank parts in stack ORDER (top → bottom).
    Empty list if from == to (no adapter needed). None if unreachable within
    max_steps. Each step uses the first available adapter for the pair.

    Handles "up-and-down" chains naturally: e.g. for from=0.625, to=1.25, no
    direct (0.625, 1.25) adapter exists in stock, but 0.625 → 1.875 (FL-A150)
    → 1.25 (FL-A151) is found via the BFS through the 1.875 intermediate.
    """
    if from_diam == to_diam:
        return []
    visited = {from_diam}
    queue: list[tuple[float, list[Tank]]] = [(from_diam, [])]
    while queue:
        next_queue: list[tuple[float, list[Tank]]] = []
        for cur, path in queue:
            if len(path) >= max_steps:
                continue
            for (a, b), adapters in adapters_by_pair.items():
                if cur == a:
                    other = b
                elif cur == b:
                    other = a
                else:
                    continue
                if other in visited:
                    continue
                new_path = path + [adapters[0]]
                if other == to_diam:
                    return new_path
                next_queue.append((other, new_path))
                visited.add(other)
        queue = next_queue
    return None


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
# Plate-cluster counts the optimizer enumerates for the center bottom mount.
# (2, 3, 4) = engine plate clusters with 2/3/4 engines, plate mass charged
# by stage_eval._engine_plate_mass according to the engine's caliber. Larger
# counts exist in stock plates but mass scales unfavorably; revisit if asked.
PLATE_CLUSTER_COUNTS = (2, 3, 4)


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

        # Radial-only engines (Thud, Spider, Twitch — no stack profile) can
        # never be a sensible solo center engine; a single Thud bolted to
        # nothing is physically nonsense. They only belong in the booster
        # slot (the asparagus pipeline picks them up from there).
        if eng_diam <= 0:
            continue

        # Determine layout options. Each option is (tank_caliber, adapter_chain),
        # where adapter_chain is the list of Tanks (top→bottom) inserted between
        # the payload and the main tanks. Empty chain = no adapter.
        # Rules:
        #   - same caliber → no adapter, tanks at engine caliber.
        #   - going UP (engine larger than top): bridge with an adapter chain
        #     (single or multi-step, e.g. 0.625 → 1.875 → 1.25). Tanks at engine.
        #   - going DOWN (engine smaller than top): two layouts considered —
        #     with adapter (tanks at engine caliber) and without (tanks at top
        #     caliber, engine attaches directly to lowest tank's bottom node).
        caliber_options: list[tuple[float, list[Tank]]] = []
        if top_diam <= 0 or eng_diam <= 0 or eng_diam == top_diam:
            caliber_options.append((eng_diam if eng_diam > 0 else top_diam, []))
        else:
            chain = _find_adapter_chain(adapters_by_pair, top_diam, eng_diam)
            if chain is not None:
                caliber_options.append((eng_diam, chain))
            if eng_diam < top_diam:
                # No-adapter "going-down" option: tanks at top caliber.
                caliber_options.append((top_diam, []))
        if not caliber_options:
            continue  # going UP and no adapter chain available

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

        for n in ENGINE_COUNTS:
            engine_dry = n * engine.mass_t
            for tank_caliber, adapter_chain in caliber_options:
                eng_tanks = _tanks_for_caliber(tank_caliber, mode)
                # Adapter chain (zero or more adapters): each contributes its
                # own dry + fuel mass.
                adapter_dry = sum(a.dry_mass_t for a in adapter_chain)
                adapter_fuel = sum(_tank_fuel_mass(a, densities, wanted) for a in adapter_chain)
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
                    if adapter_chain:
                        # Adapters sit at the top of the stack, in chain order
                        # (smallest-bridging-face first).
                        tank_groups = [
                            TankGroup(tank_part_id=a.part_id, count=1)
                            for a in adapter_chain
                        ] + tank_groups

                    spec = StageInput(
                        name=f"{engine.title} x{n}",
                        engines=[EngineGroup(engine_part_id=engine.part_id, count=n)],
                        tanks=tank_groups,
                        payload_t=req.payload_t,
                        environment=req.environment,  # type: ignore[arg-type]
                        body=req.body,
                        twr_min=req.twr_min,
                    )
                    # Pass the topmost adapter (if any) for legacy stack annotation;
                    # full chain rendering is handled by evaluate_stage's stack walk.
                    top_adapter = adapter_chain[0] if adapter_chain else None
                    cand = _try_candidate(spec, req, catalog, objective_weights, top_diam, eng_diam, top_adapter)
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


# =============================================================================
# Max-ΔV mode (mirrors the spreadsheet workflow):
#   Given payload + TWR min + caliber + env + body, find the engine + tank
#   configuration that MAXIMIZES achievable ΔV while satisfying TWR ≥ min and
#   aspect ≤ cap. There is NO ΔV target — pile on tanks until TWR pins.
#
# Pure analytical solution per (engine, count) for the no-booster case:
#   wet_mass = payload + n·m_engine + tanks_dry + fuel
#   For ratio-r LFO tanks (stock 1/9): tanks_dry = fuel × r/(1-r) ≈ fuel/8
#   TWR ≥ τ ⟺ thrust ≥ τ·g_local·wet_mass
#       → fuel ≤ (thrust/(τ·g_local) − payload − n·m_engine) × (1−r)
#   Then ΔV = Isp·g₀·ln(wet/(wet − fuel)).
# We then snap fuel to a discrete tank packing and reverify constraints.
# =============================================================================


@dataclass(frozen=True)
class MaxDvRequirements:
    """Per-stage inputs for the max-ΔV optimizer.

    No ΔV target — the optimizer picks the design that maximizes ΔV under
    the TWR + aspect + caliber constraints. The user reads the resulting
    ΔV off the candidate and decides if the rocket has enough.

    `dv_min` is an OPTIONAL floor: configurations producing less ΔV are
    discarded. Default 0 = no floor (full sweep). Useful when the user
    knows the stage needs at least N m/s and wants to skip ant-class
    micro-engines that can't get there.
    """
    payload_t: float
    twr_min: float
    environment: str
    body: str = "kerbin"
    forbid_throttle_locked: bool = False
    top_caliber_m: float = 0.0
    is_landing: bool = False
    allow_asparagus: bool = False
    dv_min: float = 0.0


@dataclass
class MaxDvCandidate:
    """One concrete (engine, count, tanks, optional boosters) and its evaluated stats."""
    spec: StageInput
    evaluation: StageEvaluation
    dv_per_wet: float


_TANK_DRY_OVER_FUEL = 1.0 / 8.0  # stock LFO tanks: dry/(dry+fuel) = 1/9 → dry/fuel = 1/8


def _max_fuel_for_twr(
    payload_plus_engine_t: float,
    thrust_kn_at_twr_pressure: float,
    twr_min: float,
    g_local: float,
) -> float:
    """Closed-form: max fuel mass (tons) such that TWR at ignition ≥ twr_min,
    assuming stock 1/9-ratio LFO tanks (fuel dominates dry mass at 8:1)."""
    if twr_min <= 0:
        return float("inf")
    # thrust_N = thrust_kn × 1000; mass in tons; g_local in m/s²
    # TWR = thrust_N / (wet_mass_kg × g_local) = thrust_kn / (wet_t × g_local)
    # wet_t ≤ thrust_kn / (twr_min × g_local)
    max_wet = thrust_kn_at_twr_pressure / (twr_min * g_local)
    fuel_capacity = max_wet - payload_plus_engine_t
    if fuel_capacity <= 0:
        return 0.0
    # fuel + tanks_dry = fuel × (1 + 1/8) = fuel × 9/8
    # so fuel ≤ fuel_capacity × 8/9
    return fuel_capacity * (1.0 - _TANK_DRY_OVER_FUEL / (1 + _TANK_DRY_OVER_FUEL))


def generate_max_dv_candidates(
    req: MaxDvRequirements,
    catalog: PartCatalog,
    *,
    allowed_engines: set[str] | None = None,
    allowed_tanks: set[str] | None = None,
    top_k: int = 5,
) -> list[MaxDvCandidate]:
    """Find top-K (engine, tanks) configurations that MAXIMIZE ΔV under
    the TWR + caliber + aspect constraints.

    Strategy per engine:
      1. Closed-form solve for max fuel mass that keeps TWR ≥ twr_min.
      2. Greedy-pack tanks for that fuel target (largest tank first).
      3. Evaluate the snapped stage exactly (Tsiolkovsky + TWR check).
      4. If aspect > 6 in landing mode, peel back tanks until aspect fits.
    Then sort across engines by ΔV.
    """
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
    g_local = gravity(req.body)
    twr_pressure = 1.0 if req.environment in ("atm", "atm_to_vac") else 0.0

    candidates: list[MaxDvCandidate] = []

    # Adapter pool for caliber transitions (same logic as existing path).
    adapters_by_pair: dict[tuple[float, float], list[Tank]] = {}
    for t in eligible_tanks:
        if not t.is_adapter:
            continue
        diams = sorted({diameter_for_profile(p) for p in t.bulkhead_profiles if diameter_for_profile(p) > 0})
        for i in range(len(diams)):
            for j in range(i + 1, len(diams)):
                adapters_by_pair.setdefault((diams[i], diams[j]), []).append(t)

    def _tanks_for_caliber(diam: float, mode: EngineMode) -> list[Tank]:
        if diam <= 0:
            return [t for t in eligible_tanks if not t.is_adapter and _tank_supplies(t, _engine_compatible_resources(mode))]
        return [
            t for t in eligible_tanks
            if not t.is_adapter
            and diameter_for_part(t.bulkhead_profiles) == diam
            and _tank_supplies(t, _engine_compatible_resources(mode))
        ]

    for engine in eligible_engines:
        mode = _select_mode(engine)
        eng_diam = diameter_for_part(engine.bulkhead_profiles)
        top_diam = req.top_caliber_m

        # Radial-only engines (Thud, Spider, Twitch) never make sense as a
        # solo center engine — they belong in the booster slot. The asparagus
        # pipeline below picks them up from there.
        if eng_diam <= 0:
            continue
        # Build (tank_caliber, adapter_chain) options. The chain is a list of
        # Tank parts (top→bottom) inserted between payload and main tanks; an
        # empty list means no adapter. When going UP, the BFS finds the
        # shortest chain (single or multi-step, e.g. 0.625 → 1.875 → 1.25).
        # When going DOWN, both with-adapter and no-adapter layouts are tried.
        caliber_options: list[tuple[float, list[Tank]]] = []
        if top_diam <= 0 or eng_diam <= 0 or eng_diam == top_diam:
            caliber_options.append((eng_diam if eng_diam > 0 else top_diam, []))
        else:
            chain = _find_adapter_chain(adapters_by_pair, top_diam, eng_diam)
            if chain is not None:
                caliber_options.append((eng_diam, chain))
            if eng_diam < top_diam:
                # No-adapter "going-down" option: tanks at top caliber, engine
                # attaches to the lowest tank's bottom node.
                caliber_options.append((top_diam, []))
        if not caliber_options:
            continue  # going UP in caliber with no adapter chain available

        # SRBs: built-in fuel is fixed. Just evaluate at count=1 (and 2, 3, ...).
        if mode.engine_kind == "SolidBooster":
            for n in (1, 2, 3, 4, 6):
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
                try:
                    eval_ = evaluate_stage(spec, catalog)
                except (ValueError, KeyError):
                    continue
                # SRBs: TWR is computed at twr_pressure already by the evaluator.
                if eval_.twr_at_ignition < req.twr_min:
                    continue
                _annotate_dimensions(eval_, spec, catalog, top_diam, eng_diam, None)
                if req.is_landing and eval_.aspect_ratio > LANDING_ASPECT_HARD_REJECT:
                    continue
                if eval_.dv_m_s <= 0:
                    continue
                dv_per_wet = eval_.dv_m_s / eval_.wet_mass_t if eval_.wet_mass_t > 0 else 0
                candidates.append(MaxDvCandidate(spec=spec, evaluation=eval_, dv_per_wet=dv_per_wet))
            continue

        wanted = _engine_compatible_resources(mode)

        for tank_caliber, adapter_chain in caliber_options:
            eng_tanks = _tanks_for_caliber(tank_caliber, mode)
            if not eng_tanks:
                continue
            adapter_dry = sum(a.dry_mass_t for a in adapter_chain)
            adapter_fuel = sum(_tank_fuel_mass(a, densities, wanted) for a in adapter_chain)
            n = 1  # ENGINE_COUNTS = (1,) for center engines
            engine_dry = n * engine.mass_t
            payload_plus_engine = req.payload_t + engine_dry + adapter_dry
            engine_thrust_at_twr = n * _thrust_at_pressure(mode, twr_pressure)

            # Closed-form fuel cap from TWR constraint.
            max_fuel_total = _max_fuel_for_twr(
                payload_plus_engine, engine_thrust_at_twr, req.twr_min, g_local
            )
            # Account for fuel already provided by adapter.
            max_fuel_main_tanks = max(0.0, max_fuel_total - adapter_fuel)
            if max_fuel_main_tanks <= 0 and adapter_fuel <= 0:
                continue  # engine can't even lift the payload at this TWR

            # Snap to a tank packing at or below the cap. Greedy-largest-first
            # gives min part count; we then back off if aspect cap would fail.
            packs = _candidate_tank_packs(max_fuel_main_tanks, eng_tanks, densities, wanted, max_packs=3)
            if not packs and max_fuel_main_tanks > 0:
                # Even the smallest tank exceeds the budget — try with a bare
                # adapter (zero main tanks) if that's what's available.
                packs = [[]]

            adapter_prefix = [
                TankGroup(tank_part_id=a.part_id, count=1) for a in adapter_chain
            ]
            top_adapter = adapter_chain[0] if adapter_chain else None

            for pack in packs:
                # Snap pack down: keep removing biggest tank if any constraint fails.
                # In practice for greedy-largest-first the pack is at-or-just-above target,
                # so it should already be near the limit.
                tank_groups = adapter_prefix + [
                    TankGroup(tank_part_id=t.part_id, count=c) for t, c in pack
                ]

                spec = StageInput(
                    name=f"{engine.title}",
                    engines=[EngineGroup(engine_part_id=engine.part_id, count=n)],
                    tanks=tank_groups,
                    payload_t=req.payload_t,
                    environment=req.environment,  # type: ignore[arg-type]
                    body=req.body,
                    twr_min=req.twr_min,
                )
                try:
                    eval_ = evaluate_stage(spec, catalog)
                except (ValueError, KeyError):
                    continue
                # Iteratively peel tanks until BOTH constraints hold:
                #   1. TWR ≥ twr_min   (back off if pack pushes past the TWR cap)
                #   2. aspect ≤ 6      (landing-mode ONLY — back off long stacks)
                current_pack = list(pack)
                accepted = None
                for _peel in range(40):  # bounded iterations
                    tank_groups = adapter_prefix + [
                        TankGroup(tank_part_id=t.part_id, count=c) for t, c in current_pack
                    ]
                    spec = StageInput(
                        name=f"{engine.title}",
                        engines=[EngineGroup(engine_part_id=engine.part_id, count=n)],
                        tanks=tank_groups,
                        payload_t=req.payload_t,
                        environment=req.environment,  # type: ignore[arg-type]
                        body=req.body,
                        twr_min=req.twr_min,
                    )
                    try:
                        eval_ = evaluate_stage(spec, catalog)
                    except (ValueError, KeyError):
                        break
                    _annotate_dimensions(eval_, spec, catalog, top_diam, eng_diam, top_adapter)
                    twr_ok = eval_.twr_at_ignition >= req.twr_min * 0.999
                    aspect_ok = (
                        not req.is_landing or eval_.aspect_ratio <= LANDING_ASPECT_HARD_REJECT
                    )
                    if twr_ok and aspect_ok:
                        accepted = (spec, eval_)
                        break
                    # Peel: prefer to drop the LONGEST tank type (helps aspect)
                    # if that's the binding constraint; otherwise drop the
                    # heaviest-fuel tank (helps TWR).
                    if not current_pack:
                        break
                    if not aspect_ok and req.is_landing:
                        # Find tank with greatest length × count contribution.
                        idx = max(
                            range(len(current_pack)),
                            key=lambda i: current_pack[i][0].length_m * current_pack[i][1],
                        )
                    else:
                        # TWR-failing: drop the heaviest-fuel tank.
                        idx = max(
                            range(len(current_pack)),
                            key=lambda i: _tank_fuel_mass(current_pack[i][0], densities, wanted) * current_pack[i][1],
                        )
                    t, c = current_pack[idx]
                    if c > 1:
                        current_pack[idx] = (t, c - 1)
                    else:
                        current_pack.pop(idx)
                if accepted is None:
                    continue
                spec, eval_ = accepted
                if eval_.dv_m_s <= 0:
                    continue
                dv_per_wet = eval_.dv_m_s / eval_.wet_mass_t if eval_.wet_mass_t > 0 else 0
                candidates.append(MaxDvCandidate(spec=spec, evaluation=eval_, dv_per_wet=dv_per_wet))

    # --- Plate-cluster bottom mount (multiple identical engines) ------------
    # 2/3/4 copies of the same engine bottom-mounted on a stock engine plate.
    # Plate mass is added to dry by stage_eval based on caliber. The user's
    # rule is "no clipping" — physical plate mass enforces honest budgeting.
    for center_engine in eligible_engines:
        center_mode = _select_mode(center_engine)
        if center_mode.engine_kind == "SolidBooster":
            continue  # SRB plate-clusters are unusual; skip
        eng_diam = diameter_for_part(center_engine.bulkhead_profiles)
        top_diam = req.top_caliber_m
        if eng_diam <= 0:
            continue
        if top_diam > 0 and eng_diam != top_diam:
            continue  # adapter + plate cluster is a v2 combo
        eng_tanks = _tanks_for_caliber(eng_diam, center_mode)
        if not eng_tanks:
            continue
        wanted = _engine_compatible_resources(center_mode)
        plate_mass = _engine_plate_mass(eng_diam)

        for n_cluster in PLATE_CLUSTER_COUNTS:
            cluster_thrust = n_cluster * _thrust_at_pressure(center_mode, twr_pressure)
            cluster_dry = n_cluster * center_engine.mass_t + plate_mass
            max_fuel = _max_fuel_for_twr(
                req.payload_t + cluster_dry, cluster_thrust, req.twr_min, g_local,
            )
            if max_fuel <= 0:
                continue
            packs = _candidate_tank_packs(max_fuel, eng_tanks, densities, wanted, max_packs=1)
            if not packs:
                continue
            pack = packs[0]
            tank_groups = [TankGroup(tank_part_id=t.part_id, count=c) for t, c in pack]
            spec = StageInput(
                name=f"{n_cluster}× {center_engine.title} (plate cluster)",
                engines=[
                    EngineGroup(
                        engine_part_id=center_engine.part_id,
                        count=n_cluster,
                        layout="cluster_mount",
                    ),
                ],
                tanks=tank_groups,
                payload_t=req.payload_t,
                environment=req.environment,  # type: ignore[arg-type]
                body=req.body,
                twr_min=req.twr_min,
            )
            try:
                eval_ = evaluate_stage(spec, catalog)
            except (ValueError, KeyError):
                continue
            if eval_.dv_m_s <= 0:
                continue
            if eval_.twr_at_ignition < req.twr_min * 0.999:
                continue
            _annotate_dimensions(eval_, spec, catalog, top_diam, eng_diam, None)
            if req.is_landing and eval_.aspect_ratio > LANDING_ASPECT_HARD_REJECT:
                continue
            dv_per_wet = eval_.dv_m_s / eval_.wet_mass_t if eval_.wet_mass_t > 0 else 0
            candidates.append(
                MaxDvCandidate(spec=spec, evaluation=eval_, dv_per_wet=dv_per_wet)
            )

    # --- Multi-engine center stack -------------------------------------------
    # 1 bottom-mounted engine + N surface-attached radial engines sharing the
    # main tank's fuel (no decouplers, no separate booster tanks). All
    # engines fire together, drain together, drop together when the stage
    # is jettisoned. Classic example: Reliant core with 4× Thud radials.
    radial_candidates = [
        e for e in eligible_engines
        if e.surface_attachable
        and not _select_mode(e).is_air_breathing
        and _select_mode(e).engine_kind == "LiquidFuel"
        # SRBs would burn their built-in fuel ignoring the main tank, so they
        # don't really "share fuel" — they belong in the asparagus pipeline.
    ]
    for center_engine in eligible_engines:
        center_mode = _select_mode(center_engine)
        if center_mode.engine_kind == "SolidBooster":
            continue
        eng_diam = diameter_for_part(center_engine.bulkhead_profiles)
        top_diam = req.top_caliber_m
        if eng_diam <= 0:
            continue  # need a stack engine for the bottom mount
        if top_diam > 0 and eng_diam != top_diam:
            continue  # the no-adapter caliber path covers this elsewhere
        eng_tanks = _tanks_for_caliber(eng_diam, center_mode)
        if not eng_tanks:
            continue
        wanted = _engine_compatible_resources(center_mode)
        center_thrust_at_twr = _thrust_at_pressure(center_mode, twr_pressure)

        for radial_eng in radial_candidates:
            if radial_eng.part_id == center_engine.part_id:
                continue
            radial_mode = _select_mode(radial_eng)
            radial_diam = diameter_for_part(radial_eng.bulkhead_profiles)
            if radial_diam > 0 and radial_diam > eng_diam:
                continue  # don't strap engines bigger than the core radially
            for n_radial in (3, 4, 6, 8):
                radial_thrust_at_twr = n_radial * _thrust_at_pressure(radial_mode, twr_pressure)
                total_thrust_at_twr = center_thrust_at_twr + radial_thrust_at_twr
                engine_dry = center_engine.mass_t + n_radial * radial_eng.mass_t
                max_fuel = _max_fuel_for_twr(
                    req.payload_t + engine_dry, total_thrust_at_twr, req.twr_min, g_local,
                )
                if max_fuel <= 0:
                    continue
                packs = _candidate_tank_packs(
                    max_fuel, eng_tanks, densities, wanted, max_packs=1,
                )
                if not packs:
                    continue
                pack = packs[0]
                tank_groups = [TankGroup(tank_part_id=t.part_id, count=c) for t, c in pack]
                spec = StageInput(
                    name=f"{center_engine.title} + {n_radial}× radial {radial_eng.title}",
                    engines=[
                        EngineGroup(engine_part_id=center_engine.part_id, count=1),
                        EngineGroup(
                            engine_part_id=radial_eng.part_id,
                            count=n_radial,
                            layout="radial_strut",
                        ),
                    ],
                    tanks=tank_groups,
                    payload_t=req.payload_t,
                    environment=req.environment,  # type: ignore[arg-type]
                    body=req.body,
                    twr_min=req.twr_min,
                )
                try:
                    eval_ = evaluate_stage(spec, catalog)
                except (ValueError, KeyError):
                    continue
                if eval_.dv_m_s <= 0:
                    continue
                if eval_.twr_at_ignition < req.twr_min * 0.999:
                    continue
                if req.is_landing and eval_.aspect_ratio > LANDING_ASPECT_HARD_REJECT:
                    continue
                dv_per_wet = eval_.dv_m_s / eval_.wet_mass_t if eval_.wet_mass_t > 0 else 0
                candidates.append(
                    MaxDvCandidate(spec=spec, evaluation=eval_, dv_per_wet=dv_per_wet)
                )

    # --- Asparagus variants ---------------------------------------------------
    # Radial booster pairs (LFO with crossfeed or SRBs that drop together).
    # Booster engines include radial-only LFO (Thud, Spider, Twitch — eng_diam=0
    # but surface_attachable, attached via decoupler) and surface-attachable
    # SRBs with meaningful built-in fuel.
    if req.allow_asparagus:
        booster_engines = [
            e for e in eligible_engines
            if not _select_mode(e).is_air_breathing
            and (
                (_select_mode(e).engine_kind == "SolidBooster"
                 and e.surface_attachable
                 and e.builtin_fuel.get("SolidFuel", 0) >= 100)
                or _select_mode(e).engine_kind == "LiquidFuel"
            )
        ]
        # Per booster engine: largest matching LFO tank (radial-only engines
        # with no stack profile fall back to small stack tanks). SRBs use no
        # extra tanks (built-in fuel).
        booster_choices: list[tuple[Engine, list[TankGroup]]] = []
        for be in booster_engines:
            bm = _select_mode(be)
            if bm.engine_kind == "SolidBooster":
                booster_choices.append((be, []))
                continue
            bdiam = diameter_for_part(be.bulkhead_profiles)
            if bdiam <= 0:
                # Radial-only LFO (Thud, Spider, Twitch): use the smallest
                # available LFO stack tank as the booster's fuel.
                compat = [
                    t for t in eligible_tanks
                    if not t.is_adapter
                    and diameter_for_part(t.bulkhead_profiles) in (0.625, 1.25)
                    and _tank_supplies(t, _engine_compatible_resources(bm))
                ]
            else:
                compat = [
                    t for t in eligible_tanks
                    if not t.is_adapter
                    and diameter_for_part(t.bulkhead_profiles) == bdiam
                    and _tank_supplies(t, _engine_compatible_resources(bm))
                ]
            if not compat:
                continue
            largest = max(
                compat,
                key=lambda t: _tank_fuel_mass(t, densities, _engine_compatible_resources(bm)),
            )
            booster_choices.append((be, [TankGroup(tank_part_id=largest.part_id, count=1)]))

        # Pick the lightest surface-attachable LFO engine (Spider / Twitch /
        # Thud-class) for use as a radial cluster strapped to each booster
        # instance. Only applied when the booster's bottom engine is itself a
        # stack engine (eng_diam > 0): putting clusters on a Thud booster
        # doesn't make geometric sense.
        booster_cluster_engine: Engine | None = None
        cluster_candidates = [
            e for e in eligible_engines
            if e.surface_attachable
            and not _select_mode(e).is_air_breathing
            and _select_mode(e).engine_kind == "LiquidFuel"
        ]
        if cluster_candidates:
            booster_cluster_engine = min(cluster_candidates, key=lambda x: x.mass_t)

        # For each (center engine, booster_engine, n_pairs), build a candidate.
        # Pair counts cover 2/4/6/8 radial engines (the standard KSP symmetry
        # set). Center fuel is packed at a few fractions of the TWR-cap so
        # the optimizer sees both "small core + heavy boost" and "big core +
        # light boost" variants.
        for engine in eligible_engines:
            mode = _select_mode(engine)
            if mode.engine_kind == "SolidBooster":
                continue  # SRB as center is rare
            eng_diam = diameter_for_part(engine.bulkhead_profiles)
            top_diam = req.top_caliber_m
            if eng_diam <= 0:
                continue  # radial — already a booster
            if top_diam > 0 and eng_diam != top_diam:
                continue  # adapter + asparagus is a v2 combo
            eng_tanks_compat = _tanks_for_caliber(eng_diam, mode)
            if not eng_tanks_compat:
                continue
            wanted = _engine_compatible_resources(mode)

            n_center = 1
            center_dry = n_center * engine.mass_t
            center_thrust_at_twr = n_center * _thrust_at_pressure(mode, twr_pressure)

            # Center fuel cap from CENTER thrust alone — boosters add extra
            # thrust at ignition, so real TWR will exceed the floor.
            max_center_fuel = _max_fuel_for_twr(
                req.payload_t + center_dry, center_thrust_at_twr, req.twr_min, g_local,
            )
            if max_center_fuel <= 0:
                continue

            for fuel_frac in (0.4, 0.7):
                center_target = max_center_fuel * fuel_frac
                packs = _candidate_tank_packs(
                    center_target, eng_tanks_compat, densities, wanted, max_packs=1,
                )
                if not packs:
                    continue
                pack = packs[0]
                tank_groups = [TankGroup(tank_part_id=t.part_id, count=c) for t, c in pack]

                for booster_eng, booster_tanks in booster_choices:
                    # Sensibility filter: stack-attach boosters bigger than the
                    # center engine are absurd to build (mounting 8× Skippers
                    # around a Reliant doesn't fit). Radial-only engines
                    # (eng_diam=0 like Thud/Spider/Twitch) are always allowed.
                    booster_diam = diameter_for_part(booster_eng.bulkhead_profiles)
                    if booster_diam > 0 and booster_diam > eng_diam:
                        continue
                    booster_mode = _select_mode(booster_eng)
                    booster_diam_for_cluster = diameter_for_part(booster_eng.bulkhead_profiles)
                    # Hybrid variants: also try with a 4-engine radial cluster
                    # surface-attached to the center stack. The cluster engine
                    # is the SAME as the booster engine to keep variety bounded
                    # and to surface "1 Reliant + 4-Thud cluster + 4 Thud asp
                    # boosters" patterns the user asked for.
                    hybrid_radial_options: list[int] = [0]
                    if (
                        booster_mode.engine_kind == "LiquidFuel"
                        and booster_eng.surface_attachable
                    ):
                        hybrid_radial_options.append(4)
                    # Per-booster radial cluster (multi-engine booster sub-stack):
                    # each booster instance can carry a 4-engine radial cluster of
                    # the lightest available radial LFO engine. Only meaningful
                    # when the booster's bottom engine is a stack engine.
                    booster_cluster_options: list[int] = [0]
                    if (
                        booster_cluster_engine is not None
                        and booster_diam_for_cluster > 0
                        and booster_cluster_engine.part_id != booster_eng.part_id
                        and booster_mode.engine_kind == "LiquidFuel"
                    ):
                        booster_cluster_options.append(4)
                    # Symmetry sweep: covers the standard KSP radial counts
                    # 2/3/4/6/8. Each tuple is (pair_count, group_size); total
                    # radial engines = pair_count * group_size. Asparagus uses
                    # group-by-group sequential drops for crossfeed engines
                    # and simultaneous drops for SRBs.
                    for n_pairs, group_size in (
                        (1, 2),  # 2 radials
                        (1, 3),  # 3 radials (single trio)
                        (2, 2),  # 4 radials
                        (3, 2),  # 6 radials
                        (4, 2),  # 8 radials
                    ):
                        n_radial = n_pairs * group_size
                        for hybrid_n in hybrid_radial_options:
                            for booster_cluster_n in booster_cluster_options:
                                engines_spec: list[EngineGroup] = [
                                    EngineGroup(engine_part_id=engine.part_id, count=n_center)
                                ]
                                if hybrid_n > 0:
                                    engines_spec.append(EngineGroup(
                                        engine_part_id=booster_eng.part_id,
                                        count=hybrid_n,
                                        layout="radial_strut",
                                    ))
                                hybrid_label = f" + {hybrid_n}× rad cluster" if hybrid_n > 0 else ""
                                cluster_label = (
                                    f" (each w/ {booster_cluster_n}× {booster_cluster_engine.title})"
                                    if booster_cluster_n > 0 and booster_cluster_engine is not None
                                    else ""
                                )
                                spec = StageInput(
                                    name=f"{engine.title}{hybrid_label} + {n_radial}× asp {booster_eng.title}{cluster_label}",
                                    engines=engines_spec,
                                    tanks=tank_groups,
                                    boosters=[BoosterPair(
                                        engine_part_id=booster_eng.part_id,
                                        tanks=booster_tanks,
                                        pair_count=n_pairs,
                                        group_size=group_size,
                                        asparagus=True,
                                        radial_engine_part_id=(
                                            booster_cluster_engine.part_id
                                            if booster_cluster_n > 0 and booster_cluster_engine is not None
                                            else None
                                        ),
                                        radial_count=booster_cluster_n,
                                    )],
                                    payload_t=req.payload_t,
                                    environment=req.environment,  # type: ignore[arg-type]
                                    body=req.body,
                                    twr_min=req.twr_min,
                                )
                                try:
                                    eval_ = evaluate_stage(spec, catalog)
                                except (ValueError, KeyError):
                                    continue
                                if eval_.dv_m_s <= 0:
                                    continue
                                if eval_.twr_at_ignition < req.twr_min * 0.999:
                                    continue
                                _annotate_dimensions(eval_, spec, catalog, top_diam, eng_diam, None)
                                if req.is_landing and eval_.aspect_ratio > LANDING_ASPECT_HARD_REJECT:
                                    continue
                                dv_per_wet = (
                                    eval_.dv_m_s / eval_.wet_mass_t if eval_.wet_mass_t > 0 else 0
                                )
                                candidates.append(
                                    MaxDvCandidate(spec=spec, evaluation=eval_, dv_per_wet=dv_per_wet)
                                )

    # Sort by ΔV-per-wet-mass descending: the user's stated heuristic for
    # "best engine choice given the payload". Most-efficient picks float to
    # the top; heavier asparagus/booster rigs sink unless they're paying for
    # their dead weight in raw ΔV.
    #
    # Dedupe by (center engine, radial cluster, booster ENGINE). Different
    # booster engines stay distinct, but pair_count / group_size variants of
    # the same booster engine collapse to whichever produced the highest
    # ΔV/wet — the user asked for ONE booster config per center stack
    # config, picked for efficiency, rather than five variants per row.
    candidates.sort(key=lambda c: -c.dv_per_wet)
    seen: set[tuple] = set()
    out: list[MaxDvCandidate] = []
    for c in candidates:
        # Optional ΔV floor: skip configurations that can't deliver enough
        # total ΔV. The user sets this when a stage has a known minimum
        # (e.g. 800 m/s for a Mun transfer leg) and wants the table to
        # focus on viable picks.
        if req.dv_min > 0 and c.evaluation.dv_m_s < req.dv_min:
            continue
        center_eg = c.spec.engines[0]
        # Center signature: engine + count (so 1× Reliant and 4× Reliant on a
        # plate are distinct rows).
        center_sig = (center_eg.engine_part_id, center_eg.count)
        radial_sig = tuple(
            (e.engine_part_id, e.count) for e in c.spec.engines[1:]
        )
        # Booster signature: (engine, radial-cluster-engine-or-empty). Multi-
        # engine boosters (with their own radial cluster) get a distinct row
        # from plain boosters; pair_count / group_size variants of the same
        # booster engine still collapse to whichever was most efficient.
        booster_sig = tuple(sorted(
            (bp.engine_part_id, bp.radial_engine_part_id or "")
            for bp in c.spec.boosters
        ))
        key = (center_sig, radial_sig, booster_sig)
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
        if len(out) >= top_k:
            break
    return out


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
