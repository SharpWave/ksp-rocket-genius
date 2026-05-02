// Stage-plan derivation: group mission legs into proposed stages.

import type { Leg, Environment } from './api';

export interface StagePlan {
  index: number;          // 1 = topmost (last to fire), N = bottom (first to fire)
  legs: Leg[];            // legs covered by this stage, in flight order
  dv_required: number;    // sum of leg dvs
  twr_min: number;        // max of leg twr_mins
  environment: Environment;
  body: string;
  label: string;          // human-readable summary
  requires_throttle: boolean;  // true if any leg in the stage needs throttle control
  is_landing: boolean;          // true if any leg's action is `land` — triggers aspect penalty
}

const NON_PROPULSIVE: Set<string> = new Set([
  'stay', 'drop_subvehicle', 'redock'
]);

/**
 * Group adjacent propulsive legs that share (body, environment) into a
 * single stage. Non-propulsive events split groups (e.g. drop_subvehicle
 * forces a new stage).
 *
 * Returns stages indexed in *flight* order (index 1 = first to fire,
 * index N = last to fire = topmost stage = closest to payload).
 */
export function legsToStages(legs: Leg[]): StagePlan[] {
  const groups: Leg[][] = [];
  let current: Leg[] = [];

  for (const leg of legs) {
    if (NON_PROPULSIVE.has(leg.action)) {
      if (current.length) groups.push(current);
      current = [];
      continue;
    }
    if (leg.dv_required <= 0) continue;
    if (current.length === 0) {
      current.push(leg);
      continue;
    }
    const head = current[0];
    if (head.body === leg.body && head.environment === leg.environment) {
      current.push(leg);
    } else {
      groups.push(current);
      current = [leg];
    }
  }
  if (current.length) groups.push(current);

  return groups.map((g, i) => ({
    index: i + 1,
    legs: g,
    dv_required: g.reduce((s, l) => s + l.dv_required, 0),
    twr_min: g.reduce((m, l) => Math.max(m, l.twr_min), 0),
    environment: g[0].environment,
    body: g[0].body,
    label: g.map((l) => l.label || l.id).join(' + '),
    requires_throttle: g.some((l) => l.requires_throttle),
    is_landing: g.some((l) => l.action === 'land')
  }));
}

/**
 * Walk the stage plan top-down for design purposes. Stage `N` is the
 * topmost (last to fire); we design it first because its payload is the
 * known final-payload mass. Stage `N-1` is below it; its payload = stage
 * N's wet mass. And so on down to stage 1 (the launch stage).
 */
export function topDownOrder(plan: StagePlan[]): StagePlan[] {
  return [...plan].reverse();
}
