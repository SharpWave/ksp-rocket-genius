// Stage-plan derivation: group mission legs into proposed stages.
//
// Phase 1 of the trip-planner / stage-designer overhaul: stages are
// auto-grouped from legs by env+body homogeneity, with no user-driven
// boundary overrides or subdivision controls. Phase 2 will replace this
// with explicit DesignedStage records that the user assembles directly.

import type { Leg, Environment } from './api';

export interface StagePlan {
  index: number;          // 1 = bottom (first to fire), N = topmost (last to fire)
  legs: Leg[];            // legs covered by this stage, in flight order
  dv_required: number;    // sum of leg dvs
  twr_min: number;        // max of leg twr_mins
  environment: Environment;
  body: string;
  label: string;          // human-readable summary
  requires_throttle: boolean;
  is_landing: boolean;
  // Set when the legs in this stage span mixed envs or bodies. The
  // optimizer evaluates with the conservative env (atm_to_vac if any
  // atm leg) and the highest-TWR leg's body, but the user should know.
  warnings: string[];
}

const NON_PROPULSIVE: Set<string> = new Set([
  'stay', 'drop_subvehicle', 'redock'
]);

/**
 * Group propulsive legs into rocket stages by env+body homogeneity.
 * Non-propulsive events (stay, drop_subvehicle, redock) always split groups.
 *
 * For mixed-env or mixed-body stages, the optimizer-facing values are:
 *   - environment: atm_to_vac if any leg is atm or atm_to_vac, else vac
 *   - body: the body of the leg with the highest twr_min
 *   - twr_min: max across all legs
 *
 * Returns stages indexed in *flight* order (index 1 = first to fire,
 * index N = last to fire = topmost stage = closest to payload).
 */
export function legsToStages(legs: Leg[]): StagePlan[] {
  const groups: Leg[][] = [];
  let current: Leg[] = [];
  let prevPropulsive: Leg | null = null;

  for (const leg of legs) {
    if (NON_PROPULSIVE.has(leg.action)) {
      if (current.length) groups.push(current);
      current = [];
      prevPropulsive = null;
      continue;
    }
    if (leg.dv_required <= 0) continue;
    const startsNew =
      prevPropulsive === null
      || leg.environment !== prevPropulsive.environment
      || leg.body !== prevPropulsive.body;
    if (current.length === 0) {
      current.push(leg);
    } else if (startsNew) {
      groups.push(current);
      current = [leg];
    } else {
      current.push(leg);
    }
    prevPropulsive = leg;
  }
  if (current.length) groups.push(current);

  return groups.map((g, i) => {
    const envs = new Set(g.map((l) => l.environment));
    const bodies = new Set(g.map((l) => l.body));
    const env: Environment = envs.has('atm_to_vac') || envs.has('atm') ? 'atm_to_vac' : 'vac';
    // For body, pick the leg with the highest twr_min (the constraint that matters most).
    const dominantTwrLeg = g.reduce((max, l) => (l.twr_min > max.twr_min ? l : max), g[0]);
    const warnings: string[] = [];
    if (envs.size > 1) {
      warnings.push(
        `Mixed environments (${[...envs].join(', ')}) — engine sized for atm-to-vac (lower effective Isp).`
      );
    }
    if (bodies.size > 1) {
      warnings.push(
        `Mixed bodies (${[...bodies].join(', ')}) — TWR computed against ${dominantTwrLeg.body} (the leg with the highest TWR requirement).`
      );
    }
    return {
      index: i + 1,
      legs: g,
      dv_required: g.reduce((s, l) => s + l.dv_required, 0),
      twr_min: g.reduce((m, l) => Math.max(m, l.twr_min), 0),
      environment: env,
      body: dominantTwrLeg.body,
      label: g.map((l) => l.label || l.id).join(' + '),
      requires_throttle: g.some((l) => l.requires_throttle),
      is_landing: g.some((l) => l.action === 'land'),
      warnings,
    };
  });
}

/**
 * Walk the stage plan top-down for design purposes. Stage `N` is the
 * topmost (last to fire); we design it first because its payload is the
 * known final-payload mass. Stage `N-1` is below it; its payload = stage
 * N's wet mass. And so on down to stage 1 (the launch stage).
 */
export function topDownOrder<T extends { index: number }>(plan: T[]): T[] {
  return [...plan].reverse();
}
