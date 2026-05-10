// DesignedStage data model — flow-overhaul rewrite.
//
// Stages are designed top-down: index 0 = topmost stage (last to fire).
// Each stage's wet mass + extras (decoupler, custom hardware) propagates to
// the next stage's payload. Mission/leg coverage is gone for now — phase 2
// of the overhaul will reintroduce it as a thin layer on top of this model.
//
// The per-stage workflow: user sets payload + TWR + mode → engine sweep
// returns top-3 per class → user picks one (commits engine + count + class)
// → user picks tanks → user enters extras → user confirms → next stage.

import type {
  EnginePlate,
  EngineEfficiencyDTO,
  EngineGroup,
  HybridEfficiencyDTO,
  StageEvaluation,
  SweepMode,
  ConfigClass,
  TankGroup,
} from './api';

export type StageStatus = 'draft' | 'confirmed';

/** Plate selection for the center-multi class. Can be a stock plate from the
 *  catalog or a free-form (mass, max_mounts) override. */
export interface PlateChoice {
  part_id: string | null;       // null when user enters mass/mounts manually
  title: string;
  mass_t: number;
  max_mounts: number;
}

export interface DesignedStage {
  id: string;
  status: StageStatus;

  // ---- inputs ----
  /** When non-null, overrides the propagated payload from the stage above. */
  payload_t_override: number | null;
  /** Always-on TWR floor at Kerbin gravity (burn-time floor). */
  twr_kerbin: number;
  /** Optional TWR floor at `body`'s gravity (lift-off on Mun, Vall, etc.).
   *  Null = no body constraint; the engine sweep uses Kerbin TWR alone. */
  twr_body: number | null;
  /** Body name for `twr_body` — only meaningful when twr_body is set. */
  body: string;
  sweep_mode: SweepMode;
  /** "I'll drain non-burned resources before launch" — typical for Nerv on
   *  an LFO tank where the player drains Oxidizer to avoid dead weight. */
  drain_unused_resources: boolean;
  plate: PlateChoice | null;

  // ---- class / engine commit ----
  config_class: ConfigClass | null;
  /** The engine sweep result the user picked (snapshot — preserved even if
   *  inputs change so the user can see what they originally committed to).
   *  EngineEfficiencyDTO for single-engine classes, HybridEfficiencyDTO for
   *  hybrid (center + radial). Both share `fuel_wet_t` for the tank target. */
  picked: EngineEfficiencyDTO | HybridEfficiencyDTO | null;
  /** The engine groups firing in this stage. Single-engine classes commit
   *  one entry; `hybrid` commits two (center + radial). */
  engine_groups: EngineGroup[];

  // ---- manual tank picker ----
  tank_groups: TankGroup[];

  // ---- inter-stage extras (decoupler + custom hardware) ----
  decoupler_mass_t: number;
  custom_hardware_mass_t: number;

  // ---- live evaluation (server-computed via /api/evaluate) ----
  evaluation: StageEvaluation | null;
}

let stageIdCounter = 0;
export function freshStageId(): string {
  stageIdCounter++;
  return `stage-${stageIdCounter}-${Date.now().toString(36)}`;
}

/** Make a fresh draft stage. Pass a number for `seedPayload` to set an explicit
 *  payload (used for the first/topmost stage); pass `null` to leave it
 *  unset so `effectivePayload()` propagates from the stage above. */
export function newDraftStage(seedPayload: number | null = null): DesignedStage {
  return {
    id: freshStageId(),
    status: 'draft',
    payload_t_override: seedPayload,
    twr_kerbin: 1.0,
    twr_body: null,
    body: 'mun',
    sweep_mode: 'vac_only',
    drain_unused_resources: false,
    plate: null,
    config_class: null,
    picked: null,
    engine_groups: [],
    tank_groups: [],
    decoupler_mass_t: 0,
    custom_hardware_mass_t: 0,
    evaluation: null,
  };
}

/** Mass added between this stage and the one below (decoupler + hardware). */
export function stageExtrasMass(stage: DesignedStage): number {
  return stage.decoupler_mass_t + stage.custom_hardware_mass_t;
}

/** Wet mass of the confirmed stage as it sits on the launchpad (engines +
 *  tanks + payload). Falls back to 0 when no evaluation is available yet. */
export function stageWetMass(stage: DesignedStage): number {
  return stage.evaluation?.wet_mass_t ?? 0;
}

/** Resolve the effective payload mass for a stage at index `i`. Uses the
 *  override when set; otherwise propagates from the stage immediately above
 *  (its wet mass + that stage's extras). For the topmost stage with no
 *  override, returns 0 — UIs should require an explicit payload there. */
export function effectivePayload(stages: DesignedStage[], i: number): number {
  const stage = stages[i];
  if (stage.payload_t_override !== null) return stage.payload_t_override;
  if (i === 0) return 0;
  const above = stages[i - 1];
  return stageWetMass(above) + stageExtrasMass(above);
}

/** Cumulative dV across all confirmed stages (drafts contribute 0). */
export function cumulativeDv(stages: DesignedStage[]): number {
  return stages.reduce(
    (s, st) => s + (st.status === 'confirmed' ? (st.evaluation?.dv_m_s ?? 0) : 0),
    0,
  );
}

// ---------------------------------------------------------------------------
// Sidelined exports — kept so LegCoveragePanel.svelte (and any future phase-2
// mission-design layer) still type-checks. The new flow doesn't reference
// these; they're here only to avoid breaking sidelined components.
export const NON_PROPULSIVE_ACTIONS: Set<string> = new Set([
  'stay', 'drop_subvehicle', 'redock',
]);
