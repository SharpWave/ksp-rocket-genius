<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import {
    evaluateStage,
    getAllLegs,
    getCalibers,
    getMaxDvCandidates,
    getMissionTemplates,
    getParts,
    getUnlocked,
    listSaves,
    type CaliberOption,
    type Environment,
    type Leg,
    type LegAction,
    type MaxDvResponse,
    type MissionTemplate,
    type PartCatalog,
    type SaveSummary,
    type StageInput,
    type TankGroup
  } from '$lib/api';
  import EngineTable, { type CandSortKey } from '$lib/components/EngineTable.svelte';
  import TankEditor from '$lib/components/TankEditor.svelte';
  import LiveStageStats from '$lib/components/LiveStageStats.svelte';
  import LegCoveragePanel from '$lib/components/LegCoveragePanel.svelte';
  import {
    allClaimedLegIds,
    defaultsForLegs,
    greedyClaimedLegs,
    legsByIds,
    newDraftStage,
    NON_PROPULSIVE_ACTIONS,
    unclaimedPropulsiveLegs,
    type DesignedStage
  } from '$lib/designed_stages';

  // --- Data ----------------------------------------------------------------
  let catalog = $state<PartCatalog | null>(null);
  let templates = $state<MissionTemplate[]>([]);
  let saves = $state<SaveSummary[]>([]);
  let loadError = $state<string | null>(null);

  // --- Mission state -------------------------------------------------------
  let selectedTemplateId = $state<string>('mun_land_return');
  let legs = $state<Leg[]>([]);
  // Total initial payload mass at launch — covers capsule + lander + every sub-vehicle.
  // Mid-mission drops (set per drop_subvehicle leg in `dropMassByLegId`) are subtracted
  // from this when computing each stage's effective payload.
  let initialPayloadMass = $state(2.7);
  // Mass dropped at each drop_subvehicle leg, keyed by leg.id. Default 0.
  let dropMassByLegId = $state<Record<string, number>>({});
  let calibers = $state<CaliberOption[]>([]);
  let finalCaliberM = $state(1.25); // 1.25m = Mk1 pod, the most common

  // Catalog of all atomic legs the user can add manually.
  let availableLegs = $state<Leg[]>([]);
  let pickerLegId = $state<string>('');
  let customFormOpen = $state(false);
  // Counter for generating unique IDs on manual adds (so the same stock
  // leg can appear multiple times in the trip without ID collisions).
  let legIdCounter = $state(0);
  // Custom-leg form fields
  let customLabel = $state('');
  let customAction = $state<LegAction>('transfer');
  let customBody = $state('kerbin');
  let customDv = $state(500);
  let customEnv = $state<Environment>('vac');
  let customTwr = $state(0.4);

  const ALL_ACTIONS: LegAction[] = [
    'launch', 'transfer', 'capture', 'land', 'ascend',
    'dock', 'deorbit', 'return', 'stay', 'drop_subvehicle', 'redock'
  ];
  const ALL_BODIES = [
    'kerbin', 'mun', 'minmus', 'moho', 'eve', 'gilly',
    'duna', 'ike', 'dres', 'jool', 'laythe', 'vall', 'tylo', 'bop', 'pol', 'eeloo'
  ];
  const THROTTLE_REQUIRED_ACTIONS: Set<LegAction> = new Set([
    'land', 'ascend', 'dock', 'redock', 'deorbit'
  ]);
  // Atomic legs that don't belong to any standard body (events, generic markers).
  let otherLegs = $derived(availableLegs.filter((l) => !ALL_BODIES.includes(l.body)));

  // --- Parts filter --------------------------------------------------------
  let allowedEngines = $state<Set<string>>(new Set());
  let allowedTanks = $state<Set<string>>(new Set());
  let partsExpanded = $state(false);
  let selectedSave = $state<string>('');
  let saveLoadStatus = $state<string>('');

  // Candidate-table sort key (shared across all stage cards). ΔV/wet is the
  // most useful "given my payload, which engine is most worth its mass" metric;
  // users can switch to raw ΔV when they want to see total burn capability.
  let candidateSort = $state<CandSortKey>('efficiency_desc');

  // --- Designed stages -----------------------------------------------------
  // Top-down ordered: index 0 = topmost (last to fire = first designed).
  // No auto-grouping from legs; the user starts with one stage and the system
  // adds more as their design grows. Each stage owns its own TWR/env/body.
  let designedStages = $state<DesignedStage[]>([]);
  // Transient — cached candidate list per stage, plus loading / error markers.
  let candidatesById = $state<Record<string, MaxDvResponse[]>>({});
  let loadingById = $state<Record<string, boolean>>({});
  let errorById = $state<Record<string, string>>({});

  // --- Bootstrap -----------------------------------------------------------
  onMount(async () => {
    try {
      [catalog, templates, saves, calibers, availableLegs] = await Promise.all([
        getParts(),
        getMissionTemplates(),
        listSaves(),
        getCalibers(),
        getAllLegs()
      ]);
      allowedEngines = new Set(catalog.engines.map((e) => e.part_id));
      allowedTanks = new Set(catalog.tanks.map((t) => t.part_id));
      applyTemplate(selectedTemplateId);
    } catch (e) {
      loadError = (e as Error).message;
    }
  });

  // Generate a unique leg ID for any leg added to the mission.
  function freshLegId(baseId: string): string {
    legIdCounter++;
    return `${baseId}-${legIdCounter}`;
  }

  function resetAllStageState() {
    designedStages = [];
    candidatesById = {};
    loadingById = {};
    errorById = {};
  }

  function applyTemplate(id: string) {
    const t = templates.find((x) => x.id === id);
    if (!t) return;
    legs = t.legs.map((l) => ({ ...l, id: freshLegId(l.id) }));
    resetAllStageState();
    dropMassByLegId = {};
  }

  function addLegFromCatalog() {
    const src = availableLegs.find((l) => l.id === pickerLegId);
    if (!src) return;
    legs = [...legs, { ...src, id: freshLegId(src.id) }];
    resetAllStageState();
  }

  function addCustomLeg() {
    const newLeg: Leg = {
      id: freshLegId('custom'),
      action: customAction,
      body: customBody,
      dv_required: customDv,
      environment: customEnv,
      twr_min: customTwr,
      label: customLabel.trim() || `Custom ${customAction} (${customBody})`,
      requires_throttle: THROTTLE_REQUIRED_ACTIONS.has(customAction),
    };
    legs = [...legs, newLeg];
    resetAllStageState();
    customLabel = '';
    customDv = 500;
  }

  function startBlankMission() {
    legs = [];
    resetAllStageState();
    dropMassByLegId = {};
  }

  function onTemplateChange() { applyTemplate(selectedTemplateId); }

  function clearLegs() {
    legs = [];
    resetAllStageState();
    dropMassByLegId = {};
  }

  function removeLeg(idx: number) {
    legs = legs.filter((_, i) => i !== idx);
    resetAllStageState();
  }
  function moveLeg(idx: number, dir: -1 | 1) {
    const j = idx + dir;
    if (j < 0 || j >= legs.length) return;
    const next = [...legs];
    [next[idx], next[j]] = [next[j], next[idx]];
    legs = next;
    resetAllStageState();
  }

  // --- Save loader ---------------------------------------------------------
  async function loadSave() {
    if (!selectedSave) return;
    saveLoadStatus = 'Loading…';
    try {
      const u = await getUnlocked(selectedSave);
      if (u.sandbox) {
        saveLoadStatus = `${selectedSave} is sandbox — all ${u.engine_part_ids.length} engines and ${u.tank_part_ids.length} tanks enabled.`;
      } else {
        saveLoadStatus = `Loaded ${u.engine_part_ids.length} engines and ${u.tank_part_ids.length} tanks from ${selectedSave}.`;
      }
      allowedEngines = new Set(u.engine_part_ids);
      allowedTanks = new Set(u.tank_part_ids);
      candidatesById = {};
    } catch (e) {
      saveLoadStatus = `Failed: ${(e as Error).message}`;
    }
  }

  // --- Drop accounting -----------------------------------------------------
  function dropsBeforeLegId(legId: string): number {
    const flightIdx = legs.findIndex((l) => l.id === legId);
    if (flightIdx <= 0) return 0;
    let total = 0;
    for (let i = 0; i < flightIdx; i++) {
      if (legs[i].action === 'drop_subvehicle') {
        total += dropMassByLegId[legs[i].id] ?? 0;
      }
    }
    return total;
  }

  // Total drops accumulated across the whole mission. Used as a fallback when
  // a stage has no claims yet (treat as if it fires at the very end).
  let totalDropMass = $derived(
    legs.reduce(
      (s, l) => s + (l.action === 'drop_subvehicle' ? (dropMassByLegId[l.id] ?? 0) : 0),
      0,
    ),
  );

  function dropsBeforeStageAt(idx: number): number {
    const ds = designedStages[idx];
    if (!ds || ds.claimed_leg_ids.length === 0) {
      // No claims yet: assume this stage fires after every drop.
      return totalDropMass;
    }
    // Earliest claimed leg in flight order.
    const earliestId = ds.claimed_leg_ids[0];
    return dropsBeforeLegId(earliestId);
  }

  // --- Payload + caliber propagation ---------------------------------------
  function stagePayloadAt(idx: number): number {
    if (idx < 0 || idx >= designedStages.length) return NaN;
    const ds = designedStages[idx];
    if (ds.payload_t_override != null) return ds.payload_t_override;

    const top = designedStages[0];
    if (!top) return NaN;
    let prevDrops = dropsBeforeStageAt(0);
    let payload = (initialPayloadMass - prevDrops) + top.extra_mass_t;
    if (idx === 0) return payload;

    for (let i = 0; i < idx; i++) {
      const cur = designedStages[i];
      const below = designedStages[i + 1];
      if (!cur.evaluation) return NaN;
      if (!below) return NaN;
      const dropsBelow = dropsBeforeStageAt(i + 1);
      const dropsBetween = prevDrops - dropsBelow;
      payload = cur.evaluation.wet_mass_t + below.extra_mass_t + dropsBetween;
      prevDrops = dropsBelow;
    }
    return payload;
  }

  function stageTopCaliberAt(idx: number): number {
    if (idx < 0 || idx >= designedStages.length) return finalCaliberM;
    const ds = designedStages[idx];
    if (ds.top_caliber_m != null) return ds.top_caliber_m;
    if (idx === 0) return finalCaliberM;
    const above = designedStages[idx - 1];
    const aboveBottom = above?.evaluation?.bottom_diameter_m ?? finalCaliberM;
    // Default: the wider of (stage-above's engine caliber) and (rocket's main
    // caliber). A narrow-waist upper stage (e.g. 1.25m → Ant 0.625m) doesn't
    // constrain everything below — a fairing or wider decoupler can bridge
    // back up to the main rocket width. The user can always override.
    return Math.max(aboveBottom, finalCaliberM);
  }

  // --- Stage mutations -----------------------------------------------------
  function updateStageAt(idx: number, patch: Partial<DesignedStage>): DesignedStage | null {
    if (idx < 0 || idx >= designedStages.length) return null;
    const next = [...designedStages];
    const merged = { ...next[idx], ...patch };
    next[idx] = merged;
    designedStages = next;
    return merged;
  }

  // Greedy-fill claimed_leg_ids from the stage's current evaluation, unless
  // the user has manually touched coverage on this stage. Skipped when no
  // evaluation is available yet.
  function recomputeClaimsFor(idx: number) {
    const ds = designedStages[idx];
    if (!ds || ds.user_touched_coverage || !ds.evaluation) return;
    const others = designedStages.filter((_, i) => i !== idx);
    const alreadyClaimed = allClaimedLegIds(others);
    const newClaimed = greedyClaimedLegs(legs, alreadyClaimed, ds.evaluation.dv_m_s);
    if (sameStrings(newClaimed, ds.claimed_leg_ids)) return;
    updateStageAt(idx, { claimed_leg_ids: newClaimed });
  }

  function sameStrings(a: string[], b: string[]): boolean {
    if (a.length !== b.length) return false;
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return false;
    return true;
  }

  // Drop everything below `idx` in the rocket (designed-later stages whose
  // payloads were sized against this one). Used when this stage's wet mass,
  // extra mass, or environment changes.
  function dropStagesBelow(idx: number) {
    if (idx < 0 || idx >= designedStages.length - 1) return;
    const dropped = designedStages.slice(idx + 1);
    designedStages = designedStages.slice(0, idx + 1);
    const newCands = { ...candidatesById };
    for (const ds of dropped) delete newCands[ds.id];
    candidatesById = newCands;
  }

  // Push a fresh draft stage at the bottom of the rocket, defaulted from the
  // remaining unclaimed legs. The seed legs feed into env/TWR/body defaults.
  function appendDraftStage() {
    const unclaimed = unclaimedPropulsiveLegs(legs, designedStages);
    if (unclaimed.length === 0) return;
    const draft = newDraftStage(unclaimed);
    designedStages = [...designedStages, draft];
    // Kick off the candidate fetch for the new stage so the engine table
    // populates without a manual click. Defer one tick so designedStages is
    // observable inside fetchCandidatesFor.
    queueMicrotask(() => {
      const newIdx = designedStages.findIndex((s) => s.id === draft.id);
      if (newIdx >= 0) fetchCandidatesFor(newIdx);
    });
  }

  // ===== Live-evaluation infrastructure =====================================
  // Race-safe sequence numbers per stage: only the latest /api/evaluate result
  // is allowed to write back, so rapid +/- clicks don't clobber state with a
  // stale response.
  const evalSeqByStage: Record<string, number> = {};
  let evaluatingById = $state<Record<string, boolean>>({});

  async function reevaluateStage(idx: number) {
    const ds = designedStages[idx];
    if (!ds || !ds.engine_part_id) return;
    const payload = stagePayloadAt(idx);
    if (Number.isNaN(payload)) return;

    const seq = (evalSeqByStage[ds.id] ?? 0) + 1;
    evalSeqByStage[ds.id] = seq;
    evaluatingById = { ...evaluatingById, [ds.id]: true };

    const input: StageInput = {
      name: ds.id,
      engines: [{ engine_part_id: ds.engine_part_id, count: ds.engine_count }],
      tanks: ds.tank_groups,
      payload_t: payload,
      environment: ds.environment,
      body: ds.twr_body,
      twr_min: ds.twr_min,
    };

    try {
      const evaluation = await evaluateStage(input);
      if (evalSeqByStage[ds.id] !== seq) return;
      const curIdx = designedStages.findIndex((s) => s.id === ds.id);
      if (curIdx < 0) return;
      updateStageAt(curIdx, { evaluation });
      recomputeClaimsFor(curIdx);
    } catch (e) {
      if (evalSeqByStage[ds.id] !== seq) return;
      errorById = { ...errorById, [ds.id]: (e as Error).message };
    } finally {
      if (evalSeqByStage[ds.id] === seq) {
        evaluatingById = { ...evaluatingById, [ds.id]: false };
      }
    }
  }

  // ===== Pick / edit / confirm flow =========================================
  function loadCandidate(idx: number, c: MaxDvResponse) {
    const ds = designedStages[idx];
    if (!ds) return;
    updateStageAt(idx, {
      status: 'draft',
      engine_part_id: c.spec.engines[0]?.engine_part_id ?? null,
      engine_count: c.spec.engines[0]?.count ?? 1,
      tank_groups: c.spec.tanks,
      // Use the candidate's evaluation immediately so the user sees stats
      // without waiting for /api/evaluate to round-trip.
      evaluation: c.evaluation,
    });
    recomputeClaimsFor(idx);
    // If the user re-picks an engine on a stage that already has stages below,
    // those stages were sized against a different wet mass — drop them.
    dropStagesBelow(idx);
  }

  function onTanksChanged(idx: number, next: TankGroup[]) {
    const ds = designedStages[idx];
    if (!ds) return;
    updateStageAt(idx, { tank_groups: next });
    reevaluateStage(idx);
  }

  function invalidateCandidates(idx: number) {
    const ds = designedStages[idx];
    if (!ds) return;
    const newCands = { ...candidatesById };
    delete newCands[ds.id];
    candidatesById = newCands;
    // No engine picked yet → re-fetch immediately so the engine table refreshes.
    if (!ds.engine_part_id) fetchCandidatesFor(idx);
  }

  function onTwrMinChange(idx: number, value: number) {
    if (!Number.isFinite(value) || value < 0) return;
    updateStageAt(idx, { twr_min: value });
    reevaluateStage(idx);
    invalidateCandidates(idx);
  }
  function onDvMinChange(idx: number, value: number) {
    if (!Number.isFinite(value) || value < 0) return;
    updateStageAt(idx, { dv_min: value });
    invalidateCandidates(idx);
  }
  function onAsparagusToggle(idx: number) {
    const ds = designedStages[idx];
    if (!ds) return;
    updateStageAt(idx, { allow_asparagus: !ds.allow_asparagus });
    invalidateCandidates(idx);
  }
  function onTwrBodyChange(idx: number, body: string) {
    updateStageAt(idx, { twr_body: body });
    reevaluateStage(idx);
    invalidateCandidates(idx);
  }
  function onEnvChange(idx: number, env: Environment) {
    updateStageAt(idx, { environment: env });
    reevaluateStage(idx);
    invalidateCandidates(idx);
  }
  function onTopCaliberChange(idx: number, caliberM: number | null) {
    const v = caliberM != null && Number.isFinite(caliberM) && caliberM > 0 ? caliberM : null;
    updateStageAt(idx, { top_caliber_m: v });
    invalidateCandidates(idx);
  }

  function onClaimToggle(idx: number, legId: string) {
    const ds = designedStages[idx];
    if (!ds) return;
    const claimed = new Set(ds.claimed_leg_ids);
    if (claimed.has(legId)) claimed.delete(legId);
    else claimed.add(legId);
    // Preserve flight order in the array form.
    const claimed_leg_ids = legs.filter((l) => claimed.has(l.id)).map((l) => l.id);
    updateStageAt(idx, { claimed_leg_ids, user_touched_coverage: true });
  }

  function onAutoFillCoverage(idx: number) {
    const ds = designedStages[idx];
    if (!ds || !ds.evaluation) return;
    const others = designedStages.filter((_, i) => i !== idx);
    const alreadyClaimed = allClaimedLegIds(others);
    const newClaimed = greedyClaimedLegs(legs, alreadyClaimed, ds.evaluation.dv_m_s);
    updateStageAt(idx, { claimed_leg_ids: newClaimed, user_touched_coverage: false });
  }

  function confirmStage(idx: number) {
    const ds = designedStages[idx];
    if (!ds || !ds.engine_part_id || !ds.evaluation) return;
    updateStageAt(idx, { status: 'confirmed' });
    // If propulsive legs remain unclaimed, automatically open the next draft.
    const remaining = unclaimedPropulsiveLegs(legs, designedStages);
    const hasNextDraft = idx + 1 < designedStages.length;
    if (remaining.length > 0 && !hasNextDraft) {
      appendDraftStage();
    }
  }

  function discardStage(idx: number) {
    if (idx < 0 || idx >= designedStages.length) return;
    const dropped = designedStages.slice(idx);
    // Keep stages above; remove this one + everything below.
    designedStages = designedStages.slice(0, idx);
    const newCands = { ...candidatesById };
    for (const ds of dropped) delete newCands[ds.id];
    candidatesById = newCands;
    // Open a fresh draft at this position so the user can re-pick.
    appendDraftStage();
  }

  function onExtraMassChange(idx: number, value: number) {
    if (!Number.isFinite(value) || value < 0) return;
    updateStageAt(idx, { extra_mass_t: value });
    // Stages below see a different payload now — drop them.
    dropStagesBelow(idx);
    // Re-evaluate this stage too — its own payload (if topmost) doesn't
    // depend on extra_mass, but other formulas may have shifted.
    reevaluateStage(idx);
  }

  // --- Effects: seed + auto-fetch ------------------------------------------
  // Seed exactly one draft stage when legs first appear and none exists yet.
  $effect(() => {
    if (legs.length === 0) return;
    untrack(() => {
      if (designedStages.length === 0) {
        appendDraftStage();
      }
    });
  });

  // For every stage without engine selected, ensure its candidate list is
  // populated so the engine table renders without a manual click.
  $effect(() => {
    if (!catalog) return;
    untrack(() => {
      for (let i = 0; i < designedStages.length; i++) {
        const ds = designedStages[i];
        if (ds.engine_part_id) continue;
        if (candidatesById[ds.id] || loadingById[ds.id]) continue;
        fetchCandidatesFor(i);
      }
    });
  });

  // --- Candidate fetching --------------------------------------------------
  // Vac-only stages: drop only engines that produce ZERO thrust in vacuum —
  // pure jets whose every mode requires IntakeAir (Whiplash, Wheesley,
  // Goliath, Panther). Multi-mode engines like the RAPIER stay because their
  // closed-cycle mode fires fine in vacuum. Every chemical/nuclear/electric
  // engine is fair game; the user sorts and picks via the table.
  function engineAllowedForEnv(partId: string, env: Environment): boolean {
    if (env !== 'vac') return true;
    if (!catalog) return true;
    const e = catalog.engines.find((x) => x.part_id === partId);
    if (!e) return true;
    return !e.modes.every((m) => m.propellants.some((p) => p.name === 'IntakeAir'));
  }

  async function fetchCandidatesFor(idx: number) {
    const ds = designedStages[idx];
    if (!ds) return;
    const payload = stagePayloadAt(idx);
    if (Number.isNaN(payload)) return;
    loadingById = { ...loadingById, [ds.id]: true };
    errorById = { ...errorById, [ds.id]: '' };
    try {
      const allowAsp = ds.allow_asparagus;
      const allowedForEnv = [...allowedEngines].filter((eid) =>
        engineAllowedForEnv(eid, ds.environment),
      );
      const cands = await getMaxDvCandidates({
        payload_t: payload,
        twr_min: ds.twr_min,
        environment: ds.environment,
        body: ds.twr_body,
        allowed_engines: allowedForEnv,
        allowed_tanks: [...allowedTanks],
        forbid_throttle_locked: ds.forbid_throttle_locked,
        top_caliber_m: stageTopCaliberAt(idx),
        is_landing: ds.is_landing,
        allow_asparagus: allowAsp,
        dv_min: ds.dv_min,
        top_k: 60
      });
      candidatesById = { ...candidatesById, [ds.id]: cands };
    } catch (e) {
      errorById = { ...errorById, [ds.id]: (e as Error).message };
      candidatesById = { ...candidatesById, [ds.id]: [] };
    } finally {
      loadingById = { ...loadingById, [ds.id]: false };
    }
  }

  // --- Parts filter UI -----------------------------------------------------
  function toggleEngine(part_id: string) {
    const next = new Set(allowedEngines);
    if (next.has(part_id)) next.delete(part_id);
    else next.add(part_id);
    allowedEngines = next;
    candidatesById = {};
  }
  function toggleTank(part_id: string) {
    const next = new Set(allowedTanks);
    if (next.has(part_id)) next.delete(part_id);
    else next.add(part_id);
    allowedTanks = next;
    candidatesById = {};
  }
  function selectAllEngines() {
    if (!catalog) return;
    allowedEngines = new Set(catalog.engines.map((e) => e.part_id));
    candidatesById = {};
  }
  function selectNoEngines() { allowedEngines = new Set(); candidatesById = {}; }
  function selectAllTanks() {
    if (!catalog) return;
    allowedTanks = new Set(catalog.tanks.map((t) => t.part_id));
    candidatesById = {};
  }
  function selectNoTanks() { allowedTanks = new Set(); candidatesById = {}; }

  // --- Derived rocket totals -----------------------------------------------
  let missionDvGoal = $derived(
    legs.reduce((s, l) => (NON_PROPULSIVE_ACTIONS.has(l.action) ? s : s + l.dv_required), 0)
  );

  let totals = $derived(() => {
    let mass = initialPayloadMass;
    let cost = 0;
    let dv = 0;
    let stagesDesigned = 0;
    let lastDesignedIdx = -1;
    for (let i = 0; i < designedStages.length; i++) {
      const ds = designedStages[i];
      if (ds.status !== 'confirmed' || !ds.evaluation) break;
      mass = ds.evaluation.wet_mass_t;
      cost += ds.evaluation.cost;
      dv += ds.evaluation.dv_m_s;
      stagesDesigned += 1;
      lastDesignedIdx = i;
    }
    if (lastDesignedIdx >= 0) mass += dropsBeforeStageAt(lastDesignedIdx);
    // The last designed stage's wet mass already includes extras [0..lastDesignedIdx]
    // (they're propagated through stagePayloadAt → evaluation.wet_mass_t). Only add
    // extras for stages that aren't yet propagated (undesigned ones below).
    for (let i = lastDesignedIdx + 1; i < designedStages.length; i++) {
      mass += designedStages[i].extra_mass_t;
    }
    return { mass, cost, dv, stagesDesigned };
  });

  let unclaimedRemaining = $derived(unclaimedPropulsiveLegs(legs, designedStages));
  let allClaimedSet = $derived(allClaimedLegIds(designedStages));

  let sortedEngines = $derived(
    catalog ? [...catalog.engines].sort((a, b) => a.title.localeCompare(b.title)) : []
  );
  let sortedTanks = $derived(
    catalog ? [...catalog.tanks].sort((a, b) => a.title.localeCompare(b.title)) : []
  );

  function fmtMass(t: number) { return t < 10 ? t.toFixed(2) : t.toFixed(1); }

  // Diagnostic for a stage with no candidates.
  function noCandsHint(idx: number, payload: number): string {
    const ds = designedStages[idx];
    if (!ds) return '';
    if (allowedEngines.size === 0) return 'No engines selected.';
    if (allowedTanks.size === 0) return 'No tanks selected.';
    const reasons: string[] = [];
    if (ds.twr_min >= 1 && ds.environment !== 'atm_to_vac') reasons.push(`TWR≥${ds.twr_min} in ${ds.twr_body} gravity may need a larger engine.`);
    if (payload > 50) reasons.push(`Payload ${fmtMass(payload)}t is heavy — try unlocking bigger engines or splitting the stage.`);
    return reasons.length ? reasons.join(' ') : 'No engine + tank combination from your allowed parts can hit this stage\'s constraints. Try enabling more parts, dropping TWR, or adding another stage.';
  }

  function claimedLabelsFor(ds: DesignedStage): string {
    if (ds.claimed_leg_ids.length === 0) return '(no legs claimed yet)';
    const claimed = legsByIds(legs, ds.claimed_leg_ids);
    return claimed.map((l) => l.label || l.id).join(' + ');
  }

  // Per-stage "claimed by other stages" set, for the LegCoveragePanel.
  function claimedByOthersExcept(idx: number): Set<string> {
    const out = new Set<string>();
    for (let i = 0; i < designedStages.length; i++) {
      if (i === idx) continue;
      for (const id of designedStages[i].claimed_leg_ids) out.add(id);
    }
    return out;
  }
</script>

<section class="hero">
  <p>
    Plan your trip leg-by-leg, then dial in one rocket stage at a time. Pick an engine,
    tweak tanks, and confirm. If your ΔV doesn't cover the whole mission, the next stage
    appears automatically.
  </p>
</section>

{#if loadError}
  <div class="error">
    <strong>Failed to load:</strong> <code>{loadError}</code>
    <p>Make sure the backend is running (<code>uvicorn app.main:app --reload</code>).</p>
  </div>
{:else if !catalog}
  <p>Loading parts catalog…</p>
{:else}
  {#if catalog.has_module_manager_patches}
    <div class="warn">
      <strong>Module Manager patches detected.</strong>
      Stats for parts modified by mods (ReStock, Waterfall) may not reflect patched values.
    </div>
  {/if}

  <!-- ============= Mission setup ============= -->
  <section class="card">
    <h2>1 · Trip plan</h2>
    <div class="row">
      <label>
        Template
        <select bind:value={selectedTemplateId} onchange={onTemplateChange}>
          {#each templates as t}
            <option value={t.id}>{t.name}</option>
          {/each}
        </select>
      </label>
      <label>
        Initial payload mass (t)
        <input type="number" min="0" step="0.1" bind:value={initialPayloadMass} />
        <small class="field-hint"><strong>Total launched mass:</strong> capsule + lander + every sub-vehicle. If anything gets left behind, set the dropped mass on the matching <em>drop_subvehicle</em> leg below. <strong>Don't include decouplers</strong> — those go in the per-stage field.</small>
      </label>
      <label>
        Top-of-rocket caliber
        <select bind:value={finalCaliberM} onchange={() => (candidatesById = {})}>
          {#each calibers as c}
            <option value={c.diameter_m}>{c.label}</option>
          {/each}
        </select>
        <small class="field-hint">Diameter where the topmost stage bolts onto the payload. 1.25m for a Mk1 pod.</small>
      </label>
      <button onclick={startBlankMission} class="ghost">Start blank</button>
      <button onclick={clearLegs} class="ghost">Clear legs</button>
    </div>
    <p class="hint">{templates.find((t) => t.id === selectedTemplateId)?.description ?? ''}</p>
    <ol class="legs">
      {#each legs as leg, idx}
        <li class="leg" class:leg-drop={leg.action === 'drop_subvehicle'}>
          <span class="leg-num">{idx + 1}</span>
          <span class="leg-body">
            <strong>{leg.label || leg.id}</strong>
            <small>{leg.action} · {leg.body} · {leg.environment} · ΔV {leg.dv_required} m/s · TWR≥{leg.twr_min}</small>
            {#if leg.action === 'drop_subvehicle'}
              <label class="drop-mass-row" title="Mass left behind at this point in the mission (lander, probe, etc.). Subtracted from initial payload for every stage that fires after this drop.">
                Mass dropped here (t)
                <input
                  type="number"
                  min="0"
                  step="0.1"
                  value={dropMassByLegId[leg.id] ?? 0}
                  onchange={(e) => {
                    const v = parseFloat((e.target as HTMLInputElement).value) || 0;
                    dropMassByLegId = { ...dropMassByLegId, [leg.id]: v };
                    resetAllStageState();
                  }}
                />
              </label>
            {/if}
          </span>
          <span class="leg-actions">
            <button class="tiny" onclick={() => moveLeg(idx, -1)} disabled={idx === 0}>↑</button>
            <button class="tiny" onclick={() => moveLeg(idx, 1)} disabled={idx === legs.length - 1}>↓</button>
            <button class="tiny" onclick={() => removeLeg(idx)}>×</button>
          </span>
        </li>
      {/each}
    </ol>

    <!-- Add leg controls -->
    <div class="add-leg-row">
      <label class="add-leg-picker">
        Add leg from catalog
        <select bind:value={pickerLegId}>
          <option value="">— pick a leg —</option>
          {#each ALL_BODIES as b}
            {@const bodyLegs = availableLegs.filter((l) => l.body === b)}
            {#if bodyLegs.length}
              <optgroup label={b}>
                {#each bodyLegs as l}
                  <option value={l.id}>{l.label || l.id}</option>
                {/each}
              </optgroup>
            {/if}
          {/each}
          {#if otherLegs.length}
            <optgroup label="events">
              {#each otherLegs as l}
                <option value={l.id}>{l.label || l.id}</option>
              {/each}
            </optgroup>
          {/if}
        </select>
      </label>
      <button onclick={addLegFromCatalog} disabled={!pickerLegId}>+ Add</button>
      <button class="ghost" onclick={() => (customFormOpen = !customFormOpen)}>
        {customFormOpen ? '× Cancel custom' : '+ Custom leg'}
      </button>
    </div>

    {#if customFormOpen}
      <div class="custom-leg-form">
        <div class="row">
          <label>
            Label
            <input type="text" placeholder="e.g. LKO → Eve high orbit" bind:value={customLabel} />
          </label>
          <label>
            Action
            <select bind:value={customAction}>
              {#each ALL_ACTIONS as a}<option value={a}>{a}</option>{/each}
            </select>
          </label>
          <label>
            Body
            <select bind:value={customBody}>
              {#each ALL_BODIES as b}<option value={b}>{b}</option>{/each}
            </select>
          </label>
        </div>
        <div class="row">
          <label>
            Environment
            <select bind:value={customEnv}>
              <option value="vac">vac</option>
              <option value="atm">atm</option>
              <option value="atm_to_vac">atm_to_vac</option>
            </select>
          </label>
          <label>
            ΔV (m/s)
            <input type="number" min="0" step="10" bind:value={customDv} />
          </label>
          <label>
            TWR min
            <input type="number" min="0" step="0.1" bind:value={customTwr} />
          </label>
          <button onclick={() => { addCustomLeg(); customFormOpen = false; }}>+ Add custom leg</button>
        </div>
      </div>
    {/if}
  </section>

  <!-- ============= Parts filter ============= -->
  <section class="card">
    <button class="collapsible-btn" onclick={() => (partsExpanded = !partsExpanded)}>
      <h2>
        2 · Available parts ({allowedEngines.size}/{catalog.engines.length} engines,
        {allowedTanks.size}/{catalog.tanks.length} tanks)
        <span class="chev">{partsExpanded ? '▾' : '▸'}</span>
      </h2>
    </button>
    <div class="row save-row">
      <label>
        Load from save
        <select bind:value={selectedSave}>
          <option value="">— pick a save —</option>
          {#each saves as s}
            <option value={s.name}>{s.name}</option>
          {/each}
        </select>
      </label>
      <button onclick={loadSave} disabled={!selectedSave}>Load unlocked parts</button>
      <button class="ghost" onclick={() => { selectAllEngines(); selectAllTanks(); saveLoadStatus = 'All parts enabled (sandbox).'; }}>Sandbox (all)</button>
      <button class="ghost" onclick={() => { selectNoEngines(); selectNoTanks(); saveLoadStatus = ''; }}>Clear all</button>
    </div>
    {#if saveLoadStatus}
      <p class="hint">{saveLoadStatus}</p>
    {/if}
    {#if partsExpanded}
      <div class="parts-grid">
        <div>
          <div class="parts-head">
            <strong>Engines</strong>
            <span>
              <button class="tiny" onclick={selectAllEngines}>all</button>
              <button class="tiny" onclick={selectNoEngines}>none</button>
            </span>
          </div>
          <div class="parts-scroll">
            {#each sortedEngines as e}
              <label class="check">
                <input type="checkbox" checked={allowedEngines.has(e.part_id)} onchange={() => toggleEngine(e.part_id)} />
                {e.title}
                <small>{e.mass_t}t · {e.modes[0].max_thrust_kn}kN</small>
              </label>
            {/each}
          </div>
        </div>
        <div>
          <div class="parts-head">
            <strong>Tanks</strong>
            <span>
              <button class="tiny" onclick={selectAllTanks}>all</button>
              <button class="tiny" onclick={selectNoTanks}>none</button>
            </span>
          </div>
          <div class="parts-scroll">
            {#each sortedTanks as t}
              <label class="check">
                <input type="checkbox" checked={allowedTanks.has(t.part_id)} onchange={() => toggleTank(t.part_id)} />
                {t.title}
                <small>{t.dry_mass_t}t dry</small>
              </label>
            {/each}
          </div>
        </div>
      </div>
    {/if}
  </section>

  <!-- ============= Design loop ============= -->
  <section class="card">
    <h2>3 · Design rocket (top-down)</h2>
    {#if missionDvGoal > 0 || totals().stagesDesigned > 0}
      {@const dvPct = missionDvGoal > 0 ? Math.min(100, 100 * totals().dv / missionDvGoal) : 0}
      <div class="dv-progress">
        <div class="dv-progress-label">
          <strong>ΔV so far: {totals().dv.toFixed(0)} m/s</strong>
          {#if missionDvGoal > 0}
            <span class="dv-progress-goal">
              / {missionDvGoal.toFixed(0)} m/s mission goal
              <span class:dv-met={totals().dv >= missionDvGoal}>
                ({totals().dv >= missionDvGoal ? '✓ enough' : `need ${(missionDvGoal - totals().dv).toFixed(0)} more`})
              </span>
            </span>
          {/if}
        </div>
        {#if missionDvGoal > 0}
          <div class="dv-progress-bar">
            <div class="dv-progress-fill" class:dv-met={totals().dv >= missionDvGoal} style="width: {dvPct}%"></div>
          </div>
        {/if}
      </div>
    {/if}
    {#if legs.length === 0}
      <p class="hint"><em>No trip plan — pick a mission template above.</em></p>
    {:else if designedStages.length === 0}
      <p class="hint"><em>Seeding first stage…</em></p>
    {:else}
      {#each designedStages as ds, i (ds.id)}
        {@const designed = ds.status === 'confirmed' && ds.evaluation ? ds : null}
        {@const payload = stagePayloadAt(i)}
        {@const cands = candidatesById[ds.id] || []}
        {@const loading = loadingById[ds.id]}
        {@const error = errorById[ds.id]}
        {@const ready = !Number.isNaN(payload)}
        {@const claimedByOthers = claimedByOthersExcept(i)}
        <div class="stage" class:stage-confirmed={designed} class:stage-draft={!designed}>
          <div class="stage-head">
            <span class="stage-head-left">
              <strong>Stage {i + 1}</strong>
              <small class="stage-claim-summary">{claimedLabelsFor(ds)}</small>
            </span>
          </div>

          <!-- Stage params: payload, TWR, body, env, top caliber, decoupler -->
          <div class="stage-stats">
            <span><b>Payload:</b> {ready ? `${fmtMass(payload)}t` : '—'}</span>
            <span class="extra-input" title="Sea-level thrust-to-weight at ignition required at the chosen body. 1.3+ for Kerbin launch, 1.5+ for Mun ascent.">
              <b>TWR ≥</b>
              <input
                type="number"
                step="0.1"
                min="0"
                value={ds.twr_min}
                onchange={(e) => onTwrMinChange(i, parseFloat((e.target as HTMLInputElement).value) || 0)}
                disabled={designed !== null}
              />
            </span>
            <span class="extra-input" title="Optional ΔV floor. Configurations below this number are dropped from the engine table. Leave at 0 for no constraint; set when the stage has a known minimum (e.g. 800 m/s for an LKO → Mun transfer).">
              <b>ΔV ≥</b>
              <input
                type="number"
                step="50"
                min="0"
                value={ds.dv_min}
                onchange={(e) => onDvMinChange(i, parseFloat((e.target as HTMLInputElement).value) || 0)}
                disabled={designed !== null}
              />
              <small class="dv-min-unit">m/s</small>
            </span>
            <span class="extra-input" title="Body whose surface gravity TWR is computed against.">
              <b>Body:</b>
              <select
                value={ds.twr_body}
                onchange={(e) => onTwrBodyChange(i, (e.target as HTMLSelectElement).value)}
                disabled={designed !== null}
              >
                {#each ALL_BODIES as b}<option value={b}>{b}</option>{/each}
              </select>
            </span>
            <span class="extra-input" title="atm = engine fires in atmosphere only; vac = vacuum only; atm_to_vac = mixed (uses lower effective Isp).">
              <b>Env:</b>
              <select
                value={ds.environment}
                onchange={(e) => onEnvChange(i, (e.target as HTMLSelectElement).value as Environment)}
                disabled={designed !== null}
              >
                <option value="vac">vac</option>
                <option value="atm">atm</option>
                <option value="atm_to_vac">atm_to_vac</option>
              </select>
            </span>
            <span class="extra-input" title="Diameter where this stage attaches to whatever sits above it. Defaults to the stage-above's engine caliber, but you can override — a fairing or wider decoupler can bridge a smaller engine to a wider stack below it (e.g. an Ant exit going back up to 1.25m). Adapters on the engine table assume this top caliber.">
              <b>Top caliber:</b>
              <select
                value={stageTopCaliberAt(i)}
                onchange={(e) => onTopCaliberChange(i, parseFloat((e.target as HTMLSelectElement).value))}
                disabled={designed !== null}
              >
                {#each calibers as c}
                  <option value={c.diameter_m}>{c.label}</option>
                {/each}
              </select>
            </span>
            <span class="extra-input" title="Mass of the decoupler / fairing / structural adapter that connects this stage to the section above. Bigger fairings (going wider than the stage above's engine) cost more mass.">
              <b>Decoupler above (t):</b>
              <input
                type="number"
                step="0.05"
                min="0"
                value={ds.extra_mass_t}
                onchange={(e) => onExtraMassChange(i, parseFloat((e.target as HTMLInputElement).value) || 0)}
              />
            </span>
            <span class="extra-input" title="When on, the optimizer also tries radial-booster configurations (asparagus crossfeed for LFO, parallel-staged SRBs). Default: on for atm_to_vac launch stages, off for vacuum / landing.">
              <label class="asparagus-toggle">
                <input
                  type="checkbox"
                  checked={ds.allow_asparagus}
                  onchange={() => onAsparagusToggle(i)}
                  disabled={designed !== null}
                />
                asparagus
              </label>
            </span>
            {#if ds.forbid_throttle_locked}
              <span class="throttle-badge" title="Stage covers a leg needing fine throttle control — SRBs excluded.">no-SRB</span>
            {/if}
            {#if ds.is_landing}
              <span class="landing-badge" title="Landing leg — tippy designs (height/diameter > 6) are rejected.">landing</span>
            {/if}
          </div>
          {#if ds.claimed_leg_ids.length > 0}
            {@const claimedWarnings = defaultsForLegs(legsByIds(legs, ds.claimed_leg_ids)).warnings}
            {#if claimedWarnings.length > 0}
              <ul class="stage-warnings">
                {#each claimedWarnings as w}
                  <li>⚠ {w}</li>
                {/each}
              </ul>
            {/if}
          {/if}

          {#if !ready}
            <p class="hint"><em>Pick a candidate for stage {i} first.</em></p>
          {:else if designed}
            <!-- Confirmed stage: compact summary + Edit. -->
            <div class="picked">
              <div>
                <strong>{designed.engine_count}× {catalog.engines.find((e) => e.part_id === designed.engine_part_id)?.title ?? designed.engine_part_id}</strong>
                {#if designed.tank_groups.length}
                  + {designed.tank_groups.map((tg) => `${tg.count}× ${catalog!.tanks.find((t) => t.part_id === tg.tank_part_id)?.title}`).join(', ')}
                {/if}
              </div>
              <div class="picked-stats">
                ΔV {designed.evaluation!.dv_m_s.toFixed(0)} m/s ·
                wet {fmtMass(designed.evaluation!.wet_mass_t)}t ·
                TWR {designed.evaluation!.twr_at_ignition.toFixed(2)} ·
                √{designed.evaluation!.cost.toFixed(0)}
              </div>
              <button class="tiny ghost" onclick={() => discardStage(i)}>change</button>
            </div>
          {:else if ds.engine_part_id}
            <!-- Draft: engine selected; tank editor + live stats + coverage + Confirm. -->
            {@const draftEngine = catalog.engines.find((e) => e.part_id === ds.engine_part_id)}
            <div class="draft-area">
              <div class="draft-engine-header">
                <strong>{ds.engine_count}× {draftEngine?.title ?? ds.engine_part_id}</strong>
                <small>Dial in tanks below — ΔV updates live.</small>
              </div>
              <TankEditor
                tankGroups={ds.tank_groups}
                {catalog}
                {calibers}
                {allowedTanks}
                defaultCaliberM={stageTopCaliberAt(i)}
                onChange={(next) => onTanksChanged(i, next)}
              />
              <LiveStageStats
                evaluation={ds.evaluation}
                loading={evaluatingById[ds.id] ?? false}
                claimedDv={legsByIds(legs, ds.claimed_leg_ids).reduce((s, l) => s + l.dv_required, 0)}
                twrMin={ds.twr_min}
              />
              <LegCoveragePanel
                {legs}
                claimedLegIds={ds.claimed_leg_ids}
                {claimedByOthers}
                coveredDv={ds.evaluation?.dv_m_s ?? 0}
                onToggle={(legId) => onClaimToggle(i, legId)}
                onAutoFill={() => onAutoFillCoverage(i)}
              />
              <div class="draft-actions">
                <button onclick={() => confirmStage(i)} disabled={!ds.evaluation || ds.tank_groups.length === 0}>Confirm stage</button>
                <button class="ghost" onclick={() => discardStage(i)}>Discard</button>
              </div>
            </div>
          {:else}
            <!-- No selection: engine table. -->
            <div class="cand-area">
              {#if loading}
                <p>Generating candidates…</p>
              {:else if error}
                <p class="error-inline">{error}</p>
              {:else if cands.length === 0 && !candidatesById[ds.id]}
                <button onclick={() => fetchCandidatesFor(i)}>Suggest engines</button>
              {:else if cands.length === 0}
                <div class="no-cands">
                  <strong>No viable candidates.</strong>
                  <p>{noCandsHint(i, payload)}</p>
                  <button class="tiny" onclick={() => fetchCandidatesFor(i)}>Try again</button>
                </div>
              {:else}
                <EngineTable
                  {cands}
                  {catalog}
                  isLanding={ds.is_landing}
                  bind:sortKey={candidateSort}
                  onPick={(c) => loadCandidate(i, c)}
                />
              {/if}
            </div>
          {/if}
        </div>
      {/each}
      {#if unclaimedRemaining.length > 0 && designedStages.length > 0 && designedStages[designedStages.length - 1].status === 'confirmed'}
        <div class="add-stage-row">
          <button onclick={appendDraftStage}>+ Add next stage ({unclaimedRemaining.length} leg{unclaimedRemaining.length === 1 ? '' : 's'} still to cover)</button>
        </div>
      {/if}
    {/if}
  </section>

  <!-- ============= Totals ============= -->
  {#if totals().stagesDesigned > 0}
    <section class="card totals">
      <h2>Rocket totals</h2>
      <div class="row totals-row">
        <span><b>Stages designed:</b> {totals().stagesDesigned} / {designedStages.length}</span>
        <span><b>Total launch mass:</b> {fmtMass(totals().mass)} t</span>
        <span><b>Rocket ΔV:</b> {totals().dv.toFixed(0)} m/s</span>
        {#if missionDvGoal > 0}
          <span><b>Mission goal:</b> {missionDvGoal.toFixed(0)} m/s</span>
          <span class:dv-met={totals().dv >= missionDvGoal}>
            {totals().dv >= missionDvGoal ? '✓ goal met' : `${(missionDvGoal - totals().dv).toFixed(0)} m/s short`}
          </span>
        {/if}
        <span><b>Total cost:</b> √{totals().cost.toFixed(0)}</span>
      </div>
      {#if unclaimedRemaining.length > 0}
        <p class="hint unclaimed-hint">
          ⚠ <strong>{unclaimedRemaining.length} leg{unclaimedRemaining.length === 1 ? '' : 's'} unclaimed:</strong>
          {unclaimedRemaining.map((l) => l.label || l.id).join(', ')}
        </p>
      {/if}
    </section>
  {/if}
{/if}

<style>
  .hero p { color: #8b949e; }
  .card {
    background: #161b22;
    border: 1px solid #2d333b;
    border-radius: 6px;
    padding: 1rem 1.25rem;
    margin-bottom: 1.25rem;
  }
  .card h2 { margin: 0 0 0.75rem 0; font-size: 1rem; color: #f0f6fc; }
  .collapsible-btn {
    background: none; border: none; padding: 0; margin: 0;
    color: inherit; cursor: pointer; width: 100%; text-align: left; font: inherit;
  }
  .collapsible-btn h2 { margin: 0 0 0.75rem 0; }
  .collapsible-btn:hover h2 { color: #fff; }
  .chev { color: #6e7681; float: right; font-weight: normal; }
  .row { display: flex; flex-wrap: wrap; gap: 1rem; align-items: end; }
  .save-row { margin-bottom: 0.5rem; }
  .row label { display: block; font-size: 0.85rem; color: #8b949e; flex: 1 1 auto; min-width: 120px; }
  input, select {
    width: 100%; background: #0d1117; color: #e6edf3;
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.4rem 0.5rem; font: inherit; margin-top: 0.25rem;
  }
  button {
    background: #1f6feb; color: #fff; border: none; border-radius: 4px;
    padding: 0.45rem 0.85rem; font: inherit; cursor: pointer;
  }
  button:hover { background: #388bfd; }
  button.ghost { background: transparent; border: 1px solid #2d333b; color: #8b949e; }
  button.ghost:hover { color: #e6edf3; border-color: #6e7681; }
  button.tiny { padding: 0.15rem 0.45rem; font-size: 0.78rem; }
  button:disabled { opacity: 0.4; cursor: not-allowed; }
  .hint { color: #6e7681; font-size: 0.85rem; margin: 0.5rem 0 0; }
  small { color: #6e7681; font-size: 0.78rem; }
  .legs { list-style: none; padding: 0; margin: 1rem 0 0; }
  .leg {
    display: grid; grid-template-columns: 28px 1fr auto;
    gap: 0.75rem; padding: 0.4rem 0; border-bottom: 1px solid #21262d;
  }
  .leg-num { color: #6e7681; }
  .leg-body small { display: block; }
  .leg-actions { display: flex; gap: 0.25rem; }
  .parts-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 1.25rem; margin-top: 0.75rem; }
  .parts-head {
    display: flex; justify-content: space-between; align-items: center;
    padding-bottom: 0.5rem; border-bottom: 1px solid #21262d; margin-bottom: 0.4rem;
  }
  .parts-scroll { max-height: 280px; overflow-y: auto; padding-right: 0.5rem; }
  .check {
    display: flex; align-items: baseline; gap: 0.5rem;
    font-size: 0.85rem; padding: 0.2rem 0;
  }
  .check input { width: auto; margin: 0; }
  .check small { margin-left: auto; }
  .stage {
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.75rem 1rem; margin-bottom: 0.75rem; background: #0d1117;
  }
  .stage-confirmed { border-color: #1d4928; }
  .stage-draft { border-color: #1f3855; }
  .stage-head {
    display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem;
  }
  .stage-head-left { display: flex; align-items: baseline; gap: 0.5rem; flex-wrap: wrap; }
  .stage-claim-summary { color: #8b949e; font-size: 0.82rem; }
  .stage-stats {
    display: flex; flex-wrap: wrap; gap: 0.6rem 1.1rem;
    font-size: 0.85rem; color: #8b949e; margin: 0.5rem 0;
    align-items: baseline;
  }
  .stage-stats b { color: #c9d1d9; font-weight: 500; }
  .extra-input { display: inline-flex; align-items: baseline; gap: 0.4rem; flex-wrap: wrap; }
  .extra-input input, .extra-input select {
    width: auto; min-width: 70px; margin: 0; padding: 0.15rem 0.35rem;
    font-size: 0.82rem;
  }
  .field-hint {
    display: block; color: #6e7681; font-size: 0.78rem;
    font-weight: normal; margin-top: 0.25rem; line-height: 1.35;
  }
  .field-hint strong { color: #c9d1d9; }
  .throttle-badge {
    background: #2d1f1f; color: #f0c674; border: 1px solid #6c4413;
    padding: 0.05rem 0.4rem; border-radius: 3px; font-size: 0.75rem;
  }
  .landing-badge {
    background: #1f2d1f; color: #b3e0a0; border: 1px solid #436f2c;
    padding: 0.05rem 0.4rem; border-radius: 3px; font-size: 0.75rem;
  }
  .asparagus-toggle {
    display: inline-flex; align-items: center; gap: 0.3rem;
    font-size: 0.85rem; color: #c9d1d9;
    cursor: pointer; user-select: none;
  }
  .asparagus-toggle input { width: auto; margin: 0; }
  .stage-warnings {
    margin: 0.25rem 0 0.5rem; padding-left: 1.25rem;
    color: #f0c674; font-size: 0.8rem; list-style: none;
  }
  .stage-warnings li { padding: 0.15rem 0; }
  .leg-drop { background: #1a1a26; border-left: 3px solid #6e6efa; }
  .drop-mass-row {
    display: inline-flex; align-items: baseline; gap: 0.4rem;
    margin-top: 0.25rem; font-size: 0.78rem; color: #b3b3d6;
  }
  .drop-mass-row input { width: 70px; margin: 0; padding: 0.15rem 0.35rem; }
  .add-leg-row {
    display: flex; align-items: end; gap: 0.75rem;
    margin-top: 1rem; padding-top: 0.75rem; border-top: 1px solid #21262d;
  }
  .add-leg-picker { flex: 1; min-width: 200px; }
  .custom-leg-form {
    margin-top: 0.75rem; padding: 0.75rem 1rem;
    background: #0d1117; border: 1px solid #2d333b; border-radius: 4px;
  }
  .custom-leg-form .row { margin-bottom: 0.5rem; }
  .custom-leg-form .row:last-child { margin-bottom: 0; }
  .picked {
    background: #0f2416; border: 1px solid #1d4928;
    border-radius: 4px; padding: 0.5rem 0.75rem;
    display: flex; justify-content: space-between; align-items: center; gap: 1rem;
  }
  .picked-stats { font-size: 0.85rem; color: #8b949e; font-variant-numeric: tabular-nums; }
  .cand-area {
    max-height: 540px;
    overflow-y: auto;
    border: 1px solid #1f2933;
    border-radius: 4px;
    margin-top: 0.5rem;
  }
  .draft-area {
    margin-top: 0.5rem;
    border: 1px solid #1f3855; border-radius: 4px;
    background: #0a1a2e1a; padding: 0.6rem 0.75rem;
  }
  .draft-engine-header {
    display: flex; align-items: baseline; gap: 0.75rem; flex-wrap: wrap;
    margin-bottom: 0.3rem;
  }
  .draft-engine-header strong { color: #f0f6fc; font-size: 0.95rem; }
  .draft-engine-header small { color: #8b949e; font-size: 0.8rem; }
  .draft-actions {
    display: flex; gap: 0.6rem; margin-top: 0.6rem;
  }
  .add-stage-row {
    margin-top: 0.5rem;
    text-align: center;
  }
  .add-stage-row button {
    background: #1f3855; border: 1px dashed #4a87d6;
    color: #b3d9ff;
  }
  .add-stage-row button:hover { background: #2a4669; color: #fff; }
  .no-cands {
    background: #2d1f1f; border: 1px solid #6f1c1c; border-radius: 4px;
    padding: 0.6rem 0.85rem; color: #f0c674;
  }
  .no-cands strong { color: #ffb4b4; }
  .totals { background: #0a1a2e; border-color: #1f3855; }
  .totals-row span { color: #c9d1d9; font-size: 0.95rem; }
  .totals-row b { color: #f0f6fc; }
  .unclaimed-hint { color: #f0c674; }
  .unclaimed-hint strong { color: #ffb4b4; }
  .dv-met { color: #7dd87d; }
  .dv-progress {
    margin: 0.5rem 0 1rem; padding: 0.6rem 0.75rem;
    background: #0d1117; border: 1px solid #2d333b; border-radius: 4px;
  }
  .dv-progress-label { display: flex; justify-content: space-between; align-items: baseline; gap: 0.75rem; flex-wrap: wrap; font-size: 0.9rem; }
  .dv-progress-label strong { color: #f0f6fc; }
  .dv-progress-goal { color: #8b949e; }
  .dv-progress-bar {
    margin-top: 0.4rem; height: 6px;
    background: #21262d; border-radius: 3px; overflow: hidden;
  }
  .dv-progress-fill {
    height: 100%; background: #4a87d6; transition: width 0.2s;
  }
  .dv-progress-fill.dv-met { background: #7dd87d; }
  .warn {
    background: #4d2d09; color: #f0c674; border: 1px solid #6c4413;
    padding: 0.6rem 0.85rem; border-radius: 4px; margin-bottom: 1rem;
  }
  .error {
    background: #3f1010; border: 1px solid #6f1c1c; color: #ffb4b4;
    padding: 0.75rem 1rem; border-radius: 4px;
  }
  .error-inline { color: #ffb4b4; }
</style>
