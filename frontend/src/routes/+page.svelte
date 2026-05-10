<script lang="ts">
  import { onMount } from 'svelte';
  import {
    evaluateStage,
    getCalibers,
    getEngineSweep,
    getParts,
    getUnlocked,
    listSaves,
    type CaliberOption,
    type ConfigClass,
    type EngineEfficiencyDTO,
    type EngineGroup,
    type EnginePlate,
    type EngineSweepResponse,
    type HybridEfficiencyDTO,
    type PartCatalog,
    type SaveSummary,
    type StageInput,
    type SweepMode,
    type TankGroup,
  } from '$lib/api';
  import {
    cumulativeDv,
    effectivePayload,
    freshStageId,
    newDraftStage,
    stageExtrasMass,
    stageWetMass,
    type DesignedStage,
    type PlateChoice,
  } from '$lib/designed_stages';
  import ClassWinnerTable from '$lib/components/ClassWinnerTable.svelte';
  import CumulativeDvBar from '$lib/components/CumulativeDvBar.svelte';
  import LiveStageStats from '$lib/components/LiveStageStats.svelte';
  import StageExtras from '$lib/components/StageExtras.svelte';
  import TankEditor from '$lib/components/TankEditor.svelte';

  // ---- catalog / parts filter --------------------------------------------
  let catalog = $state<PartCatalog | null>(null);
  let calibers = $state<CaliberOption[]>([]);
  let saves = $state<SaveSummary[]>([]);
  let loadError = $state<string | null>(null);

  let allowedEngines = $state<Set<string>>(new Set());
  let allowedTanks = $state<Set<string>>(new Set());
  let selectedSave = $state<string>('');
  let saveLoadStatus = $state<string>('');
  let partsExpanded = $state(false);

  // ---- design state ------------------------------------------------------
  let stages = $state<DesignedStage[]>([]);
  let targetDv = $state<number | null>(null);     // optional rocket-wide ΔV target

  // Per-stage transient state (sweep results + loading flags).
  let sweepById = $state<Record<string, EngineSweepResponse>>({});
  let sweepLoadingById = $state<Record<string, boolean>>({});
  let evalLoadingById = $state<Record<string, boolean>>({});
  let errorById = $state<Record<string, string>>({});

  // ---- bootstrap ---------------------------------------------------------
  onMount(async () => {
    try {
      [catalog, calibers, saves] = await Promise.all([
        getParts(), getCalibers(), listSaves(),
      ]);
      allowedEngines = new Set(catalog.engines.map((e) => e.part_id));
      allowedTanks = new Set(catalog.tanks.map((t) => t.part_id));
      // Seed with one draft stage at payload=2.0t, TWR=1.0 — the planning-
      // conversation example. User can edit anything.
      stages = [{ ...newDraftStage(2.0), id: freshStageId() }];
    } catch (e) {
      loadError = (e as Error).message;
    }
  });

  // ---- save loader -------------------------------------------------------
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
      sweepById = {};                       // invalidate stale sweeps
    } catch (e) {
      saveLoadStatus = `Failed: ${(e as Error).message}`;
    }
  }
  function selectAllParts() {
    if (!catalog) return;
    allowedEngines = new Set(catalog.engines.map((e) => e.part_id));
    allowedTanks = new Set(catalog.tanks.map((t) => t.part_id));
    saveLoadStatus = 'All parts enabled.';
    sweepById = {};
  }

  // ---- stage mutation helpers --------------------------------------------
  function updateStage(i: number, patch: Partial<DesignedStage>) {
    if (i < 0 || i >= stages.length) return;
    const next = [...stages];
    next[i] = { ...next[i], ...patch };
    stages = next;
  }

  function appendDraft() {
    // First stage gets an explicit seed payload; appended stages inherit
    // from the stage above (null override = auto-propagate).
    const seed = stages.length === 0 ? 2.0 : null;
    stages = [...stages, { ...newDraftStage(seed), id: freshStageId() }];
  }

  function removeStage(i: number) {
    stages = stages.filter((_, j) => j !== i);
    // The next stage's auto-payload will recompute from the new neighbor above.
  }

  // ---- engine sweep (debounced auto-fetch) -------------------------------
  const sweepDebounce: Record<string, ReturnType<typeof setTimeout>> = {};

  function scheduleSweep(i: number) {
    const ds = stages[i];
    if (!ds) return;
    clearTimeout(sweepDebounce[ds.id]);
    sweepDebounce[ds.id] = setTimeout(() => runSweep(i), 250);
  }

  async function runSweep(i: number) {
    const ds = stages[i];
    if (!ds) return;
    const payload = effectivePayload(stages, i);
    if (!isFinite(payload) || payload < 0) return;
    sweepLoadingById = { ...sweepLoadingById, [ds.id]: true };
    errorById = { ...errorById, [ds.id]: '' };
    try {
      const sweep = await getEngineSweep({
        payload_t: payload,
        twr_kerbin: ds.twr_kerbin,
        twr_body: ds.twr_body,
        body: ds.body,
        sweep_mode: ds.sweep_mode,
        plate_mass_t: ds.plate?.mass_t ?? 0,
        plate_max_mounts: ds.plate?.max_mounts ?? 1,
        allowed_engines: catalog
          ? Array.from(allowedEngines).filter((id) => catalog!.engines.some((e) => e.part_id === id))
          : null,
        top_k: 3,
      });
      sweepById = { ...sweepById, [ds.id]: sweep };
    } catch (e) {
      errorById = { ...errorById, [ds.id]: (e as Error).message };
    } finally {
      sweepLoadingById = { ...sweepLoadingById, [ds.id]: false };
    }
  }

  // Auto-sweep on relevant input changes. We watch each stage's inputs that
  // affect the sweep, and re-fetch via the debounced scheduler.
  $effect(() => {
    for (let i = 0; i < stages.length; i++) {
      const s = stages[i];
      // Read every input the sweep depends on so the effect tracks them.
      void s.payload_t_override; void s.twr_kerbin; void s.twr_body; void s.body;
      void s.sweep_mode; void s.plate?.mass_t; void s.plate?.max_mounts;
      // Allowed engines too — when the save filter changes.
      void allowedEngines.size;
      // Effective payload depends on stages above, so bring those in too.
      for (let k = 0; k < i; k++) void stages[k].evaluation?.wet_mass_t;
      if (s.status === 'draft') scheduleSweep(i);
    }
  });

  // ---- pick a class winner -----------------------------------------------
  function pickClassWinner(i: number, cls: ConfigClass, row: EngineEfficiencyDTO) {
    const layout = cls === 'center_multi' ? 'cluster_mount'
                 : cls === 'radial_only'  ? 'radial_strut'
                 : 'bottom_node';
    updateStage(i, {
      config_class: cls,
      picked: row,
      engine_groups: [{ engine_part_id: row.engine_part_id, count: row.count, layout }],
      tank_groups: [],
      evaluation: null,
    });
  }

  function pickHybrid(i: number, row: HybridEfficiencyDTO) {
    const groups: EngineGroup[] = [
      {
        engine_part_id: row.center_engine_part_id,
        count: row.center_count,
        layout: row.center_count >= 2 ? 'cluster_mount' : 'bottom_node',
      },
      {
        engine_part_id: row.radial_engine_part_id,
        count: row.radial_count,
        layout: 'radial_strut',
      },
    ];
    updateStage(i, {
      config_class: 'hybrid',
      picked: row,
      engine_groups: groups,
      tank_groups: [],
      evaluation: null,
    });
  }

  // ---- manual tank picker -> live evaluation -----------------------------
  const evalSeq: Record<string, number> = {};

  async function reevaluate(i: number) {
    const ds = stages[i];
    if (!ds || !catalog || ds.engine_groups.length === 0) return;
    if (ds.tank_groups.length === 0) {
      updateStage(i, { evaluation: null });
      return;
    }
    const payload = effectivePayload(stages, i);
    if (!isFinite(payload) || payload < 0) return;
    const seq = (evalSeq[ds.id] ?? 0) + 1;
    evalSeq[ds.id] = seq;
    evalLoadingById = { ...evalLoadingById, [ds.id]: true };

    // sweep_mode → environment for the existing /api/evaluate endpoint.
    const env = ds.sweep_mode === 'vac_only' ? 'vac' : 'atm_to_vac';
    // Plate mass folds into payload ONLY when the committed config physically
    // uses the plate: center-multi always, or hybrid when its center count >= 2.
    // The plate selector can stay populated across class switches, so we gate
    // strictly on the committed config_class + count.
    const usesPlate =
      ds.config_class === 'center_multi' ||
      (ds.config_class === 'hybrid' && (ds.engine_groups[0]?.count ?? 0) >= 2);
    const platePayload = usesPlate ? (ds.plate?.mass_t ?? 0) : 0;
    // For the live stage evaluation, surface whichever TWR constraint binds
    // so the warning text reflects what the user actually has to satisfy.
    const bindBody = ds.picked?.binding === 'body';
    const evalTwrMin = bindBody ? (ds.twr_body ?? 0) : ds.twr_kerbin;
    const evalBody   = bindBody ? ds.body : 'kerbin';

    const input: StageInput = {
      name: ds.id,
      engines: ds.engine_groups,
      tanks: ds.tank_groups,
      payload_t: payload + platePayload,
      environment: env,
      body: evalBody,
      twr_min: evalTwrMin,
      drain_unused_resources: ds.drain_unused_resources,
    };
    try {
      const evaluation = await evaluateStage(input);
      if (evalSeq[ds.id] !== seq) return;
      const cur = stages.findIndex((s) => s.id === ds.id);
      if (cur >= 0) updateStage(cur, { evaluation });
    } catch (e) {
      if (evalSeq[ds.id] !== seq) return;
      errorById = { ...errorById, [ds.id]: (e as Error).message };
    } finally {
      if (evalSeq[ds.id] === seq) {
        evalLoadingById = { ...evalLoadingById, [ds.id]: false };
      }
    }
  }

  function onTankChange(i: number, tg: TankGroup[]) {
    updateStage(i, { tank_groups: tg, evaluation: null });
    // Defer a tick so the state is observable inside reevaluate.
    queueMicrotask(() => reevaluate(i));
  }

  function onExtrasChange(i: number, patch: { decoupler_mass_t: number; custom_hardware_mass_t: number }) {
    updateStage(i, patch);
  }

  // ---- confirm / unconfirm -----------------------------------------------
  function confirmStage(i: number) {
    const ds = stages[i];
    if (!ds || !ds.evaluation) return;
    updateStage(i, { status: 'confirmed' });
    // Auto-append a fresh draft below if this is the last stage.
    if (i === stages.length - 1) appendDraft();
  }
  function unconfirmStage(i: number) {
    updateStage(i, { status: 'draft' });
    // Re-sweep — the catalog filter or inputs may have changed since.
    scheduleSweep(i);
  }

  // ---- plate selection ----------------------------------------------------
  function setPlate(i: number, plate: PlateChoice | null) {
    updateStage(i, { plate });
  }

  function plateFromCatalog(p: EnginePlate): PlateChoice {
    return { part_id: p.part_id, title: p.title, mass_t: p.mass_t, max_mounts: p.max_mounts };
  }

  // ---- derived ------------------------------------------------------------
  let cumDv = $derived(cumulativeDv(stages));
  let confirmedCount = $derived(stages.filter((s) => s.status === 'confirmed').length);

  // ---- formatters ---------------------------------------------------------
  function fmt(n: number, d = 1) { return Number.isFinite(n) ? n.toFixed(d) : '—'; }

  // For the engine's caliber (used as the tank picker's default caliber). For
  // hybrid configs we use the CENTER engine's caliber — radial engines bolt
  // onto the tank stack regardless. The user can still change the caliber.
  function engineCaliber(stage: DesignedStage): number {
    if (!catalog) return 1.25;
    const primary = stage.engine_groups[0];
    if (!primary) return 1.25;
    const e = catalog.engines.find((x) => x.part_id === primary.engine_part_id);
    if (!e) return 1.25;
    const profile = e.bulkhead_profiles[0] ?? '';
    const dia = calibers.find((c) => c.label.includes(profile))?.diameter_m;
    if (dia) return dia;
    return 1.25;
  }

  // Display title for a committed stage (single or hybrid).
  function stageEngineSummary(stage: DesignedStage): string {
    if (!catalog) return '';
    if (stage.engine_groups.length === 0) return '';
    const titleFor = (id: string) => catalog!.engines.find((e) => e.part_id === id)?.title ?? id;
    return stage.engine_groups
      .map((g) => `${g.count}× ${titleFor(g.engine_part_id)}`)
      .join(' + ');
  }

  // Engine groups whose modes consume LiquidFuel without Oxidizer (Nerv) →
  // surface the "drain unused resources" toggle for any such engine in the stage.
  function stageHasLfOnlyEngine(stage: DesignedStage): boolean {
    if (!catalog) return false;
    for (const g of stage.engine_groups) {
      const e = catalog.engines.find((x) => x.part_id === g.engine_part_id);
      if (!e) continue;
      const props = new Set(
        (e.modes[0]?.propellants ?? []).map((p) => p.name).filter((n) => n !== 'IntakeAir'),
      );
      if (props.has('LiquidFuel') && !props.has('Oxidizer')) return true;
    }
    return false;
  }

  function pickedHybridKey(stage: DesignedStage): string | null {
    const p = stage.picked as HybridEfficiencyDTO | null;
    if (!p || !('center_engine_part_id' in p)) return null;
    return `${p.center_engine_part_id}:${p.center_count}+${p.radial_engine_part_id}:${p.radial_count}`;
  }

  function pickedSingleEngineId(stage: DesignedStage): string | null {
    if (!stage.picked) return null;
    if ('center_engine_part_id' in stage.picked) return null;
    return stage.picked.engine_part_id;
  }
</script>

<div class="page">
  <header class="topbar">
    <div class="title">
      <h1>KSP Rocket Genius</h1>
      <small>flow-overhaul · efficiency-first per-stage designer</small>
    </div>
    <CumulativeDvBar
      cumulativeDv={cumDv}
      confirmedStageCount={confirmedCount}
      {targetDv}
    />
    <label class="target-input">
      Target ΔV (optional)
      <input
        type="number" min="0" step="100"
        placeholder="e.g. 3400"
        value={targetDv ?? ''}
        oninput={(e) => {
          const v = (e.currentTarget as HTMLInputElement).value;
          targetDv = v === '' ? null : Number(v);
        }}
      />
    </label>
  </header>

  {#if loadError}
    <div class="error-banner">Failed to load: {loadError}</div>
  {/if}

  <details class="parts-filter" bind:open={partsExpanded}>
    <summary>Parts filter & save loader</summary>
    <div class="parts-body">
      <div class="row">
        <label>
          Save
          <select bind:value={selectedSave}>
            <option value="">— pick a save —</option>
            {#each saves as s}
              <option value={s.name}>{s.name}</option>
            {/each}
          </select>
        </label>
        <button onclick={loadSave} disabled={!selectedSave}>Load unlocked parts</button>
        <button onclick={selectAllParts} class="ghost">Enable all parts</button>
        {#if saveLoadStatus}<span class="status">{saveLoadStatus}</span>{/if}
      </div>
      {#if catalog}
        <p class="hint">
          {allowedEngines.size}/{catalog.engines.length} engines ·
          {allowedTanks.size}/{catalog.tanks.length} tanks ·
          {catalog.engine_plates.length} engine plates available
        </p>
      {/if}
    </div>
  </details>

  <main class="stages">
    {#if !catalog}
      <p class="loading">Loading catalog…</p>
    {:else}
      {#each stages as stage, i (stage.id)}
        {@const payload = effectivePayload(stages, i)}
        {@const sweep = sweepById[stage.id] ?? null}
        {@const sweepLoading = sweepLoadingById[stage.id] ?? false}
        {@const evalLoading = evalLoadingById[stage.id] ?? false}
        {@const err = errorById[stage.id]}
        <section class="stage" class:confirmed={stage.status === 'confirmed'}>
          <header class="stage-header">
            <span class="stage-num">Stage {i + 1}</span>
            <span class="stage-summary">
              {#if stage.engine_groups.length > 0 && stage.evaluation}
                {stageEngineSummary(stage)}
                · ΔV <strong>{fmt(stage.evaluation.dv_m_s, 0)}</strong> m/s
                · wet <strong>{fmt(stage.evaluation.wet_mass_t, 2)}</strong>t
              {:else}
                <em>draft — pick an engine class</em>
              {/if}
            </span>
            <span class="actions">
              {#if stage.status === 'confirmed'}
                <button class="ghost" onclick={() => unconfirmStage(i)}>Edit</button>
              {/if}
              {#if stages.length > 1}
                <button class="ghost danger" onclick={() => removeStage(i)} title="Remove this stage">×</button>
              {/if}
            </span>
          </header>

          {#if stage.status !== 'confirmed' || stage.evaluation}
            <div class="stage-body">
              <!-- Inputs -->
              <div class="inputs">
                <label>
                  Payload (t)
                  <input
                    type="number" min="0" step="0.001"
                    value={stage.payload_t_override ?? payload}
                    onblur={(e) => {
                      const v = Number((e.currentTarget as HTMLInputElement).value);
                      // null = inherit from above; explicit number = override.
                      const propagated = i > 0 ? stageWetMass(stages[i - 1]) + stageExtrasMass(stages[i - 1]) : null;
                      const override = (propagated != null && Math.abs(v - propagated) < 0.0005) ? null : v;
                      updateStage(i, { payload_t_override: override });
                    }}
                  />
                  {#if i > 0 && stage.payload_t_override === null}
                    <small>auto from stage {i}</small>
                  {/if}
                </label>
                <label>
                  Kerbin TWR min
                  <small>burn-time floor</small>
                  <input
                    type="number" min="0.01" step="0.05"
                    value={stage.twr_kerbin}
                    onblur={(e) => updateStage(i, { twr_kerbin: Number((e.currentTarget as HTMLInputElement).value) })}
                  />
                </label>
                <label>
                  Body TWR min
                  <small>optional — lift-off / landing</small>
                  <input
                    type="number" min="0" step="0.05" placeholder="—"
                    value={stage.twr_body ?? ''}
                    onblur={(e) => {
                      const v = (e.currentTarget as HTMLInputElement).value;
                      updateStage(i, { twr_body: v === '' ? null : Number(v) });
                    }}
                  />
                </label>
                <label>
                  Body
                  <select
                    value={stage.body}
                    onchange={(e) => updateStage(i, { body: (e.currentTarget as HTMLSelectElement).value })}
                  >
                    {#each ['kerbin','mun','minmus','duna','ike','dres','eve','gilly','laythe','vall','tylo','bop','pol','eeloo','moho'] as b}
                      <option value={b}>{b}</option>
                    {/each}
                  </select>
                </label>
                <label>
                  Mode
                  <select
                    value={stage.sweep_mode}
                    onchange={(e) => updateStage(i, { sweep_mode: (e.currentTarget as HTMLSelectElement).value as SweepMode })}
                  >
                    <option value="vac_only">Vacuum only</option>
                    <option value="atm_vac">Atm → vac (ascent)</option>
                  </select>
                </label>
                <label class="plate-picker">
                  Plate (center-multi)
                  <select
                    value={stage.plate?.part_id ?? ''}
                    onchange={(e) => {
                      const id = (e.currentTarget as HTMLSelectElement).value;
                      if (id === '') return setPlate(i, null);
                      const p = catalog!.engine_plates.find((x) => x.part_id === id);
                      if (p) setPlate(i, plateFromCatalog(p));
                    }}
                  >
                    <option value="">— none —</option>
                    {#each catalog.engine_plates as p}
                      <option value={p.part_id}>{p.title} · {p.mass_t.toFixed(3)}t · max {p.max_mounts}</option>
                    {/each}
                  </select>
                </label>
              </div>

              <!-- Class table -->
              <div class="block">
                <div class="block-header">
                  <h3>Engine candidates</h3>
                  {#if sweepLoading}<small class="busy">computing…</small>{/if}
                </div>
                <ClassWinnerTable
                  {sweep}
                  pickedEnginePartId={pickedSingleEngineId(stage)}
                  pickedHybridKey={pickedHybridKey(stage)}
                  pickedClass={stage.config_class}
                  disabled={stage.status === 'confirmed'}
                  onPick={(cls, row) => pickClassWinner(i, cls, row)}
                  onPickHybrid={(row) => pickHybrid(i, row)}
                />
                {#if err}<p class="err">{err}</p>{/if}
              </div>

              <!-- Tank picker (after engine commit) -->
              {#if stage.engine_groups.length > 0}
                {@const isLfOnly = stageHasLfOnlyEngine(stage)}
                <div class="block">
                  <h3>Tank picker</h3>
                  {#if isLfOnly}
                    <label class="drain-toggle">
                      <input
                        type="checkbox"
                        checked={stage.drain_unused_resources}
                        onchange={(e) => {
                          updateStage(i, { drain_unused_resources: (e.currentTarget as HTMLInputElement).checked });
                          queueMicrotask(() => reevaluate(i));
                        }}
                      />
                      <span>
                        Drain unused resources (Oxidizer) pre-launch
                        <small>This stage has an LF-only engine — drain Ox to avoid dead weight.</small>
                      </span>
                    </label>
                  {/if}
                  <TankEditor
                    tankGroups={stage.tank_groups}
                    catalog={catalog}
                    calibers={calibers}
                    allowedTanks={allowedTanks}
                    defaultCaliberM={engineCaliber(stage)}
                    fuelWetTarget={stage.picked?.fuel_wet_t ?? null}
                    onChange={(tg) => onTankChange(i, tg)}
                  />
                </div>
              {/if}

              <!-- Live evaluation -->
              {#if stage.engine_groups.length > 0 && stage.tank_groups.length > 0}
                <div class="block">
                  <h3>Live stage stats</h3>
                  <LiveStageStats
                    evaluation={stage.evaluation}
                    loading={evalLoading}
                    twrMin={stage.picked?.binding === 'body' ? (stage.twr_body ?? 0) : stage.twr_kerbin}
                  />
                </div>
              {/if}

              <!-- Extras + confirm -->
              {#if stage.engine_groups.length > 0}
                <div class="block">
                  <StageExtras
                    decouplerMass={stage.decoupler_mass_t}
                    customHardwareMass={stage.custom_hardware_mass_t}
                    onChange={(p) => onExtrasChange(i, p)}
                  />
                </div>

                <div class="confirm-row">
                  {#if stage.status === 'draft'}
                    <button
                      class="primary"
                      disabled={!stage.evaluation}
                      onclick={() => confirmStage(i)}
                    >
                      Confirm stage {i + 1}
                    </button>
                    {#if !stage.evaluation}<small>Pick at least one tank to enable confirm.</small>{/if}
                  {/if}
                </div>
              {/if}
            </div>
          {/if}
        </section>
      {/each}

      <button class="add-stage" onclick={appendDraft}>+ Add stage below</button>
    {/if}
  </main>
</div>

<style>
  :global(body) {
    background: #010409; color: #c9d1d9;
    font: 14px/1.45 system-ui, -apple-system, "Segoe UI", sans-serif;
    margin: 0;
  }
  :global(h1, h2, h3, h4) { color: #e6edf3; }
  .page { max-width: 1080px; margin: 0 auto; padding: 1rem; }
  .topbar {
    display: grid; grid-template-columns: 1fr 1fr auto;
    gap: 1rem; align-items: end;
    padding-bottom: 0.75rem; border-bottom: 1px solid #21262d;
    margin-bottom: 1rem;
  }
  .topbar h1 { margin: 0; font-size: 1.25rem; }
  .topbar small { color: #6e7681; font-size: 0.78rem; display: block; }
  .target-input { display: flex; flex-direction: column; gap: 0.2rem; font-size: 0.78rem; color: #8b949e; }
  .target-input input {
    width: 9rem; background: #0d1117; color: #e6edf3;
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.4rem 0.55rem; font: inherit;
  }
  .error-banner {
    padding: 0.6rem 0.9rem; margin-bottom: 1rem;
    background: #1d0d0d; border: 1px solid #b62324; border-radius: 4px;
    color: #ffb4b4;
  }
  .parts-filter {
    margin-bottom: 1rem;
    border: 1px solid #2d333b; border-radius: 4px;
    background: #0d1117;
  }
  .parts-filter > summary {
    padding: 0.5rem 0.75rem; cursor: pointer; user-select: none;
    color: #8b949e; font-size: 0.85rem;
  }
  .parts-body { padding: 0.5rem 0.75rem 0.75rem; border-top: 1px solid #21262d; }
  .parts-body .row { display: flex; gap: 0.5rem; align-items: end; flex-wrap: wrap; }
  .parts-body label { font-size: 0.78rem; color: #8b949e; }
  .parts-body select {
    background: #0d1117; color: #e6edf3;
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.3rem 0.45rem; font: inherit; min-width: 12rem;
  }
  .parts-body .status { color: #8b949e; font-size: 0.82rem; }
  .parts-body .hint { color: #6e7681; font-size: 0.78rem; margin: 0.5rem 0 0; }

  .stages { display: flex; flex-direction: column; gap: 0.75rem; }
  .loading { color: #6e7681; font-style: italic; }

  .stage {
    border: 1px solid #2d333b; border-radius: 6px;
    background: #0d1117;
  }
  .stage.confirmed { border-color: #1f3855; background: #0a1320; }
  .stage-header {
    display: grid; grid-template-columns: auto 1fr auto;
    gap: 0.75rem; align-items: center;
    padding: 0.5rem 0.75rem; border-bottom: 1px solid #21262d;
  }
  .stage.confirmed .stage-header { border-bottom: none; }
  .stage-num {
    color: #8b949e; font-size: 0.78rem; letter-spacing: 0.04em;
    text-transform: uppercase; font-weight: 500;
  }
  .stage-summary { color: #c9d1d9; font-size: 0.9rem; }
  .stage-summary strong { color: #e6edf3; font-variant-numeric: tabular-nums; }
  .stage-summary em { color: #6e7681; font-style: italic; }
  .actions { display: flex; gap: 0.4rem; }

  .stage-body {
    padding: 0.75rem;
    display: flex; flex-direction: column; gap: 0.75rem;
  }
  .inputs {
    display: grid; grid-template-columns: repeat(auto-fit, minmax(8rem, 1fr));
    gap: 0.5rem;
  }
  .inputs label {
    display: flex; flex-direction: column; gap: 0.15rem;
    font-size: 0.78rem; color: #8b949e;
  }
  .inputs label small { color: #6e7681; font-size: 0.72rem; }
  .inputs input, .inputs select {
    background: #0d1117; color: #e6edf3;
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.3rem 0.45rem; font: inherit;
  }
  .plate-picker { grid-column: span 2; }

  .block { display: flex; flex-direction: column; gap: 0.4rem; }
  .block-header { display: flex; justify-content: space-between; align-items: baseline; }
  .block h3 {
    margin: 0; font-size: 0.78rem;
    color: #8b949e; letter-spacing: 0.04em; text-transform: uppercase;
  }
  .busy { color: #58a6ff; font-size: 0.78rem; }
  .err { color: #ffb4b4; font-size: 0.85rem; margin: 0; }

  .confirm-row {
    display: flex; gap: 0.6rem; align-items: center;
    padding-top: 0.25rem; border-top: 1px dashed #21262d;
  }
  .confirm-row small { color: #6e7681; font-size: 0.78rem; }

  button {
    background: #1f6feb; color: #fff; border: none; border-radius: 4px;
    padding: 0.4rem 0.85rem; font: inherit; cursor: pointer;
  }
  button:hover { background: #388bfd; }
  button.primary { background: #238636; }
  button.primary:hover { background: #2ea043; }
  button.ghost {
    background: transparent; border: 1px solid #2d333b; color: #8b949e;
  }
  button.ghost:hover { color: #e6edf3; border-color: #6e7681; }
  button.ghost.danger:hover { color: #ffb4b4; border-color: #b62324; }
  button:disabled { opacity: 0.4; cursor: not-allowed; }

  .add-stage {
    align-self: stretch; background: transparent; border: 1px dashed #2d333b;
    color: #8b949e; padding: 0.5rem 0.85rem;
  }
  .add-stage:hover { color: #c9d1d9; border-color: #6e7681; }
  .drain-toggle {
    display: flex; gap: 0.5rem; align-items: flex-start;
    padding: 0.45rem 0.6rem; margin-bottom: 0.4rem;
    background: #0a1320; border: 1px solid #1f3855; border-radius: 4px;
    font-size: 0.85rem; color: #c9d1d9; cursor: pointer;
  }
  .drain-toggle input { margin-top: 0.2rem; cursor: pointer; }
  .drain-toggle small {
    display: block; color: #8b949e; font-size: 0.78rem; margin-top: 0.1rem;
  }
</style>
