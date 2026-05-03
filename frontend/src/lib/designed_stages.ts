// DesignedStage data model — Phase 2/3/4 of the trip planner / stage designer
// overhaul.
//
// Rocket stages are tracked as a top-down ordered array of DesignedStage
// records. Index 0 = topmost stage (last to fire = first designed = closest
// to payload). Each stage owns its own params (TWR, env, body, caliber,
// extra_mass) plus engine + tank choice and the set of trip legs it claims.
//
// No more auto-grouping from legs. The user starts with one stage and adds
// more as their design grows: when a confirmed stage's ΔV doesn't cover all
// remaining legs, the system adds a new draft stage below.

import type {
  Environment,
  Leg,
  StageEvaluation,
  TankGroup,
} from './api';

export type StageStatus = 'draft' | 'confirmed';

export interface DesignedStage {
  id: string;
  status: StageStatus;

  // ---- user inputs (defaults derived; all editable) ----
  payload_t_override: number | null;   // null = use propagated payload
  twr_min: number;
  twr_body: string;
  environment: Environment;
  top_caliber_m: number | null;        // null = derive from stage above
  extra_mass_t: number;                // decoupler / fairing / adapter
  forbid_throttle_locked: boolean;
  is_landing: boolean;
  allow_asparagus: boolean;            // hidden in v1; auto from env + landing
  dv_min: number;                      // optional ΔV floor; 0 = no constraint

  // ---- engine + tank selection ----
  engine_part_id: string | null;
  engine_count: number;
  tank_caliber_m: number | null;       // null = engine's caliber
  tank_groups: TankGroup[];

  // ---- live evaluation ----
  evaluation: StageEvaluation | null;

  // ---- leg coverage ----
  claimed_leg_ids: string[];           // in flight order
  user_touched_coverage: boolean;
}

/** Action types that don't consume ΔV — events / docking, never claimed. */
export const NON_PROPULSIVE_ACTIONS: Set<string> = new Set([
  'stay', 'drop_subvehicle', 'redock'
]);

let stageIdCounter = 0;

/** Generate a fresh stable id for a new draft. Independent of leg claims. */
export function freshStageId(): string {
  stageIdCounter++;
  return `stage-${stageIdCounter}-${Date.now().toString(36)}`;
}

export interface StageDefaults {
  environment: Environment;
  twr_min: number;
  twr_body: string;
  is_landing: boolean;
  forbid_throttle_locked: boolean;
  warnings: string[];
}

/**
 * Stage-level defaults derived from a set of legs:
 *   env = atm_to_vac if any atm/atm_to_vac else vac
 *   twr_min = max across all legs
 *   body = leg with the highest twr_min (the constraint that matters most)
 *   landing/throttle = OR across legs
 */
export function defaultsForLegs(legs: Leg[]): StageDefaults {
  if (legs.length === 0) {
    return {
      environment: 'vac',
      twr_min: 0.4,
      twr_body: 'kerbin',
      is_landing: false,
      forbid_throttle_locked: false,
      warnings: [],
    };
  }
  const envs = new Set(legs.map((l) => l.environment));
  const bodies = new Set(legs.map((l) => l.body));
  const env: Environment = envs.has('atm_to_vac') || envs.has('atm') ? 'atm_to_vac' : 'vac';
  const dominant = legs.reduce((max, l) => (l.twr_min > max.twr_min ? l : max), legs[0]);
  const warnings: string[] = [];
  if (envs.size > 1) {
    warnings.push(
      `Mixed environments (${[...envs].join(', ')}) — engine sized for atm-to-vac (lower effective Isp).`
    );
  }
  if (bodies.size > 1) {
    warnings.push(
      `Mixed bodies (${[...bodies].join(', ')}) — TWR computed against ${dominant.body} (the leg with the highest TWR requirement).`
    );
  }
  return {
    environment: env,
    twr_min: legs.reduce((m, l) => Math.max(m, l.twr_min), 0),
    twr_body: dominant.body,
    is_landing: legs.some((l) => l.action === 'land'),
    forbid_throttle_locked: legs.some((l) => l.requires_throttle),
    warnings,
  };
}

/**
 * Build a fresh draft DesignedStage. Defaults env/TWR/body from the legs
 * the stage is *likely* to cover (typically the latest unclaimed legs in
 * flight order, since top-down design covers terminal legs first).
 */
export function newDraftStage(seedLegs: Leg[]): DesignedStage {
  const defs = defaultsForLegs(seedLegs);
  return {
    id: freshStageId(),
    status: 'draft',
    payload_t_override: null,
    twr_min: defs.twr_min,
    twr_body: defs.twr_body,
    environment: defs.environment,
    top_caliber_m: null,
    extra_mass_t: 0,
    forbid_throttle_locked: defs.forbid_throttle_locked,
    is_landing: defs.is_landing,
    allow_asparagus: defs.environment === 'atm_to_vac' && !defs.is_landing,
    dv_min: 0,
    engine_part_id: null,
    engine_count: 1,
    tank_caliber_m: null,
    tank_groups: [],
    evaluation: null,
    claimed_leg_ids: [],
    user_touched_coverage: false,
  };
}

/**
 * Greedy backward fill: starting from the latest unclaimed propulsive leg,
 * walk in reverse flight order and claim legs as long as the running total
 * fits within the ΔV budget. Top-down design = top stages cover terminal
 * legs, so the latest leg goes first.
 *
 * Returns leg ids in flight order (earliest first).
 */
export function greedyClaimedLegs(
  legs: Leg[],
  alreadyClaimed: Set<string>,
  dvBudget: number,
  tolerance = 1.001,
): string[] {
  const claimed: string[] = [];
  let total = 0;
  for (let i = legs.length - 1; i >= 0; i--) {
    const leg = legs[i];
    if (alreadyClaimed.has(leg.id)) continue;
    if (NON_PROPULSIVE_ACTIONS.has(leg.action)) continue;
    if (leg.dv_required <= 0) continue;
    if (total + leg.dv_required > dvBudget * tolerance) break;
    claimed.push(leg.id);
    total += leg.dv_required;
  }
  return claimed.reverse();
}

/** Set of leg ids claimed by ANY of the given stages. */
export function allClaimedLegIds(stages: DesignedStage[]): Set<string> {
  const out = new Set<string>();
  for (const s of stages) for (const id of s.claimed_leg_ids) out.add(id);
  return out;
}

/** Legs in the trip not claimed by any stage and that need ΔV. */
export function unclaimedPropulsiveLegs(
  legs: Leg[],
  stages: DesignedStage[],
): Leg[] {
  const claimed = allClaimedLegIds(stages);
  return legs.filter(
    (l) =>
      l.dv_required > 0 &&
      !NON_PROPULSIVE_ACTIONS.has(l.action) &&
      !claimed.has(l.id),
  );
}

/** Look up legs by id, preserving the trip's flight order. */
export function legsByIds(legs: Leg[], ids: string[]): Leg[] {
  const set = new Set(ids);
  return legs.filter((l) => set.has(l.id));
}

/** Sum dv_required across the legs identified by the given ids. */
export function claimedDv(legs: Leg[], ids: string[]): number {
  return legsByIds(legs, ids).reduce((s, l) => s + l.dv_required, 0);
}
