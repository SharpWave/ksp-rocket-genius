// Typed (loosely) HTTP client for the backend.

export interface IspKey { pressure_atm: number; isp_s: number; }
export interface Propellant { name: string; ratio: number; ignore_for_isp: boolean; }
export interface EngineMode {
  mode_id: string;
  display_name: string | null;
  max_thrust_kn: number;
  isp_curve: IspKey[];
  propellants: Propellant[];
  engine_kind: 'LiquidFuel' | 'SolidBooster' | 'Turbine' | 'Electric' | 'Other';
  throttle_locked: boolean;
}
export interface Engine {
  part_id: string;
  title: string;
  mass_t: number;
  cost: number;
  modes: EngineMode[];
  builtin_fuel: Record<string, number>;
  bulkhead_profiles: string[];
  length_m: number;
  surface_attachable: boolean;
}
export interface Tank {
  part_id: string;
  title: string;
  dry_mass_t: number;
  cost: number;
  capacities: Record<string, number>;
  bulkhead_profiles: string[];
  length_m: number;
  surface_attachable: boolean;
}
export interface PartCatalog {
  engines: Engine[];
  tanks: Tank[];
  densities: Record<string, number>;
  install_path: string;
  parsed_at: string;
  has_module_manager_patches: boolean;
}

export type Environment = 'atm' | 'vac' | 'atm_to_vac';

export type EngineLayout = 'bottom_node' | 'cluster_mount' | 'radial_strut';
export interface EngineGroup {
  engine_part_id: string;
  mode_id?: string | null;
  count: number;
  layout?: EngineLayout;
}
export interface TankGroup { tank_part_id: string; count: number; }
export interface StageInput {
  name: string;
  engines: EngineGroup[];
  tanks: TankGroup[];
  boosters?: BoosterPair[];
  payload_t: number;
  environment: Environment;
  body: string;
  twr_min: number;
}
export interface StageEvaluation {
  name: string;
  payload_t: number;
  dry_mass_t: number;
  wet_mass_t: number;
  fuel_mass_t: number;
  total_thrust_kn: number;
  isp_eff_s: number;
  dv_m_s: number;
  twr_at_ignition: number;
  twr_at_burnout: number;
  burn_time_s: number;
  cost: number;
  length_m: number;
  top_diameter_m: number;
  bottom_diameter_m: number;
  aspect_ratio: number;
  stack: StackElement[];
  warnings: string[];
}

export type LegAction =
  | 'launch' | 'transfer' | 'capture' | 'land' | 'ascend' | 'dock'
  | 'deorbit' | 'return' | 'stay' | 'drop_subvehicle' | 'redock';

export interface Leg {
  id: string;
  action: LegAction;
  body: string;
  dv_required: number;
  environment: Environment;
  twr_min: number;
  label: string | null;
  requires_throttle: boolean;
}

export interface MissionTemplate {
  id: string;
  name: string;
  description: string;
  legs: Leg[];
}

export interface CandidateRequest {
  payload_t: number;
  dv_required: number;
  twr_min: number;
  environment: Environment;
  body: string;
  allowed_engines?: string[] | null;
  allowed_tanks?: string[] | null;
  forbid_throttle_locked?: boolean;
  top_caliber_m?: number;
  is_landing?: boolean;
  allow_asparagus?: boolean;
  objective_weights?: { mass: number; cost: number; parts: number };
  top_k?: number;
}

export interface BoosterPair {
  engine_part_id: string;
  mode_id?: string | null;
  tanks: TankGroup[];
  pair_count: number;             // number of symmetric groups
  group_size?: number;            // boosters per group; default 2 (=pair), 3 (=trio), etc.
  asparagus: boolean;
  // Optional radial cluster on each booster instance (multi-engine booster).
  radial_engine_part_id?: string | null;
  radial_mode_id?: string | null;
  radial_count?: number;
}

export interface CaliberOption { diameter_m: number; label: string; }

export async function getCalibers(): Promise<CaliberOption[]> {
  const r = await fetch('/api/calibers');
  if (!r.ok) throw new Error(`GET /api/calibers: ${r.status}`);
  return r.json();
}

export interface StackElement {
  kind: 'payload' | 'tank' | 'adapter' | 'engine';
  title: string;
  count: number;
  part_id: string | null;
  diameter_m: number;
  length_m: number;
}

export interface CandidateResponse {
  spec: StageInput;
  evaluation: StageEvaluation;
  score: number;
}

export async function getParts(): Promise<PartCatalog> {
  const r = await fetch('/api/parts');
  if (!r.ok) throw new Error(`GET /api/parts: ${r.status}`);
  return r.json();
}

export interface SaveSummary { name: string; }
export interface UnlockedParts {
  save_name: string;
  sandbox: boolean;
  engine_part_ids: string[];
  tank_part_ids: string[];
  raw_unlocked: string[];
}

export async function listSaves(): Promise<SaveSummary[]> {
  const r = await fetch('/api/saves');
  if (!r.ok) throw new Error(`GET /api/saves: ${r.status}`);
  return r.json();
}

export async function getUnlocked(saveName: string): Promise<UnlockedParts> {
  const r = await fetch(`/api/saves/${encodeURIComponent(saveName)}/unlocked`);
  if (!r.ok) throw new Error(`GET /api/saves/${saveName}/unlocked: ${r.status}`);
  return r.json();
}

export async function getMissionTemplates(): Promise<MissionTemplate[]> {
  const r = await fetch('/api/missions/templates');
  if (!r.ok) throw new Error(`GET /api/missions/templates: ${r.status}`);
  return r.json();
}

export async function getAllLegs(): Promise<Leg[]> {
  const r = await fetch('/api/missions/legs');
  if (!r.ok) throw new Error(`GET /api/missions/legs: ${r.status}`);
  return r.json();
}

export async function evaluateStage(input: StageInput): Promise<StageEvaluation> {
  const r = await fetch('/api/evaluate', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(input)
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: r.statusText }));
    throw new Error(err.detail || `POST /api/evaluate: ${r.status}`);
  }
  return r.json();
}

export async function getCandidates(req: CandidateRequest): Promise<CandidateResponse[]> {
  const r = await fetch('/api/candidates', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(req)
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: r.statusText }));
    throw new Error(err.detail || `POST /api/candidates: ${r.status}`);
  }
  return r.json();
}

// Max-ΔV mode: given (payload, TWR min, caliber, body, env), return engines
// ranked by max ΔV achievable under the constraints. Mirrors the spreadsheet
// workflow — no ΔV target.
export interface MaxDvRequest {
  payload_t: number;
  twr_min: number;
  environment: Environment;
  body: string;
  allowed_engines?: string[] | null;
  allowed_tanks?: string[] | null;
  forbid_throttle_locked?: boolean;
  top_caliber_m?: number;
  is_landing?: boolean;
  allow_asparagus?: boolean;
  dv_min?: number;       // 0 (default) = no floor; otherwise drop candidates below this ΔV
  top_k?: number;
}

export interface MaxDvResponse {
  spec: StageInput;
  evaluation: StageEvaluation;
  dv_per_wet: number;
}

export async function getMaxDvCandidates(req: MaxDvRequest): Promise<MaxDvResponse[]> {
  const r = await fetch('/api/max_dv_candidates', {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify(req)
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ detail: r.statusText }));
    throw new Error(err.detail || `POST /api/max_dv_candidates: ${r.status}`);
  }
  return r.json();
}

export function tankWetMass(tank: Tank, densities: Record<string, number>): number {
  let m = tank.dry_mass_t;
  for (const [r, amount] of Object.entries(tank.capacities)) {
    m += amount * (densities[r] ?? 0);
  }
  return m;
}
