<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import {
    getCalibers,
    getCandidates,
    getMissionTemplates,
    getParts,
    getUnlocked,
    listSaves,
    type CaliberOption,
    type CandidateResponse,
    type Leg,
    type MissionTemplate,
    type PartCatalog,
    type SaveSummary
  } from '$lib/api';
  import { legsToStages, topDownOrder, type StagePlan } from '$lib/stages';

  // --- Data ----------------------------------------------------------------
  let catalog = $state<PartCatalog | null>(null);
  let templates = $state<MissionTemplate[]>([]);
  let saves = $state<SaveSummary[]>([]);
  let loadError = $state<string | null>(null);

  // --- Mission state -------------------------------------------------------
  let selectedTemplateId = $state<string>('mun_land_return');
  let legs = $state<Leg[]>([]);
  let finalPayload = $state(2.7); // Mk1 capsule + chute + ladder, classic Mun lander
  let calibers = $state<CaliberOption[]>([]);
  let finalCaliberM = $state(1.25); // 1.25m = Mk1 pod, the most common
  // Asparagus only generated for stages where this is on; launch stage default on.
  let allowAsparagusByIndex = $state<Record<number, boolean>>({});

  // --- Parts filter --------------------------------------------------------
  let allowedEngines = $state<Set<string>>(new Set());
  let allowedTanks = $state<Set<string>>(new Set());
  let partsExpanded = $state(false);
  let selectedSave = $state<string>('');
  let saveLoadStatus = $state<string>('');

  // --- Objective weights ---------------------------------------------------
  let weightMass = $state(1.0);
  let weightCost = $state(0.02);
  let weightParts = $state(0.5);

  // --- Per-stage adjustments (extra mass for decouplers, fairings, etc.) ---
  let extraMassByIndex = $state<Record<number, number>>({});

  // --- Designed stages -----------------------------------------------------
  let designedByIndex = $state<Record<number, CandidateResponse>>({});
  let candidatesByIndex = $state<Record<number, CandidateResponse[]>>({});
  let loadingByIndex = $state<Record<number, boolean>>({});
  let errorByIndex = $state<Record<number, string>>({});

  // --- Bootstrap -----------------------------------------------------------
  onMount(async () => {
    try {
      [catalog, templates, saves, calibers] = await Promise.all([
        getParts(),
        getMissionTemplates(),
        listSaves(),
        getCalibers()
      ]);
      allowedEngines = new Set(catalog.engines.map((e) => e.part_id));
      allowedTanks = new Set(catalog.tanks.map((t) => t.part_id));
      applyTemplate(selectedTemplateId);
    } catch (e) {
      loadError = (e as Error).message;
    }
  });

  function applyTemplate(id: string) {
    const t = templates.find((x) => x.id === id);
    if (!t) return;
    legs = t.legs.map((l) => ({ ...l }));
    designedByIndex = {};
    candidatesByIndex = {};
    extraMassByIndex = {};
  }

  function onTemplateChange() { applyTemplate(selectedTemplateId); }

  function clearLegs() {
    legs = [];
    designedByIndex = {};
    candidatesByIndex = {};
    extraMassByIndex = {};
  }

  function removeLeg(idx: number) {
    legs = legs.filter((_, i) => i !== idx);
    designedByIndex = {};
    candidatesByIndex = {};
  }
  function moveLeg(idx: number, dir: -1 | 1) {
    const j = idx + dir;
    if (j < 0 || j >= legs.length) return;
    const next = [...legs];
    [next[idx], next[j]] = [next[j], next[idx]];
    legs = next;
    designedByIndex = {};
    candidatesByIndex = {};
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
      candidatesByIndex = {};
    } catch (e) {
      saveLoadStatus = `Failed: ${(e as Error).message}`;
    }
  }

  // --- Stage plan ----------------------------------------------------------
  let stagePlan = $derived(legsToStages(legs));
  let topDown = $derived(topDownOrder(stagePlan));

  function stagePayload(stageIndex: number): number {
    let payload = finalPayload + (extraMassByIndex[topDown[0]?.index] ?? 0);
    for (const s of topDown) {
      if (s.index === stageIndex) return payload;
      const designed = designedByIndex[s.index];
      if (!designed) return NaN;
      // Walking down: this stage's payload = wet mass of stage above + extra at this level.
      const idxBelow = topDown[topDown.indexOf(s) + 1]?.index;
      const extraBelow = idxBelow !== undefined ? extraMassByIndex[idxBelow] ?? 0 : 0;
      payload = designed.evaluation.wet_mass_t + extraBelow;
    }
    return NaN;
  }

  // The top diameter for a stage = the bottom diameter of the stage above
  // (its engine's caliber). The topmost stage's top diameter is the user's
  // final-stage caliber.
  function stageTopCaliber(stageIndex: number): number {
    let cal = finalCaliberM;
    for (const s of topDown) {
      if (s.index === stageIndex) return cal;
      const designed = designedByIndex[s.index];
      if (!designed) return cal;
      cal = designed.evaluation.bottom_diameter_m || cal;
    }
    return cal;
  }

  async function fetchCandidatesFor(stage: StagePlan) {
    const payload = stagePayload(stage.index);
    if (Number.isNaN(payload)) return;
    loadingByIndex = { ...loadingByIndex, [stage.index]: true };
    errorByIndex = { ...errorByIndex, [stage.index]: '' };
    try {
      const allowAsp = allowAsparagusByIndex[stage.index] ?? defaultAsparagusFor(stage);
      const cands = await getCandidates({
        payload_t: payload,
        dv_required: stage.dv_required,
        twr_min: stage.twr_min,
        environment: stage.environment,
        body: stage.body,
        allowed_engines: [...allowedEngines],
        allowed_tanks: [...allowedTanks],
        forbid_throttle_locked: stage.requires_throttle,
        top_caliber_m: stageTopCaliber(stage.index),
        is_landing: stage.is_landing,
        allow_asparagus: allowAsp,
        objective_weights: { mass: weightMass, cost: weightCost, parts: weightParts },
        top_k: 5
      });
      candidatesByIndex = { ...candidatesByIndex, [stage.index]: cands };
    } catch (e) {
      errorByIndex = { ...errorByIndex, [stage.index]: (e as Error).message };
      candidatesByIndex = { ...candidatesByIndex, [stage.index]: [] };
    } finally {
      loadingByIndex = { ...loadingByIndex, [stage.index]: false };
    }
  }

  function pickCandidate(stage: StagePlan, c: CandidateResponse) {
    const newCands = { ...candidatesByIndex };
    const newDesigned = { ...designedByIndex };
    for (const s of topDown) {
      if (s.index < stage.index) {
        delete newCands[s.index];
        delete newDesigned[s.index];
      }
    }
    candidatesByIndex = newCands;
    newDesigned[stage.index] = c;
    designedByIndex = newDesigned;
  }

  function unpickStage(stage: StagePlan) {
    const next = { ...designedByIndex };
    delete next[stage.index];
    for (const s of topDown) {
      if (s.index < stage.index) delete next[s.index];
    }
    designedByIndex = next;
    candidatesByIndex = {};
  }

  // Re-fetch candidates whenever extra mass for THIS stage changes.
  function onExtraMassChange(stage: StagePlan, value: number) {
    extraMassByIndex = { ...extraMassByIndex, [stage.index]: value };
    // Wipe candidates for this stage and below.
    const next: Record<number, CandidateResponse[]> = {};
    for (const [k, v] of Object.entries(candidatesByIndex)) {
      const ki = Number(k);
      if (ki > stage.index) next[ki] = v;
    }
    candidatesByIndex = next;
    // Wipe designs at this stage and below since payload changes.
    const newDesigned: Record<number, CandidateResponse> = {};
    for (const [k, v] of Object.entries(designedByIndex)) {
      const ki = Number(k);
      if (ki > stage.index) newDesigned[ki] = v;
    }
    designedByIndex = newDesigned;
  }

  // Auto-load top stage's candidates when ready.
  $effect(() => {
    if (!catalog) return;
    if (topDown.length === 0) return;
    const top = topDown[0];
    untrack(() => {
      if (!candidatesByIndex[top.index] && !loadingByIndex[top.index]) {
        fetchCandidatesFor(top);
      }
    });
  });

  // --- Parts filter UI -----------------------------------------------------
  function toggleEngine(part_id: string) {
    const next = new Set(allowedEngines);
    if (next.has(part_id)) next.delete(part_id);
    else next.add(part_id);
    allowedEngines = next;
    candidatesByIndex = {};
  }
  function toggleTank(part_id: string) {
    const next = new Set(allowedTanks);
    if (next.has(part_id)) next.delete(part_id);
    else next.add(part_id);
    allowedTanks = next;
    candidatesByIndex = {};
  }
  function selectAllEngines() {
    if (!catalog) return;
    allowedEngines = new Set(catalog.engines.map((e) => e.part_id));
    candidatesByIndex = {};
  }
  function selectNoEngines() { allowedEngines = new Set(); candidatesByIndex = {}; }
  function selectAllTanks() {
    if (!catalog) return;
    allowedTanks = new Set(catalog.tanks.map((t) => t.part_id));
    candidatesByIndex = {};
  }
  function selectNoTanks() { allowedTanks = new Set(); candidatesByIndex = {}; }

  // --- Derived rocket totals -----------------------------------------------
  let totals = $derived(() => {
    let mass = finalPayload;
    let cost = 0;
    let dv = 0;
    let stagesDesigned = 0;
    for (const s of topDown) {
      const d = designedByIndex[s.index];
      if (!d) break;
      mass = d.evaluation.wet_mass_t;
      cost += d.evaluation.cost;
      dv += d.evaluation.dv_m_s;
      stagesDesigned += 1;
    }
    // Add per-stage extras to total (they're real mass on the rocket).
    for (const v of Object.values(extraMassByIndex)) mass += v;
    return { mass, cost, dv, stagesDesigned };
  });

  let sortedEngines = $derived(
    catalog ? [...catalog.engines].sort((a, b) => a.title.localeCompare(b.title)) : []
  );
  let sortedTanks = $derived(
    catalog ? [...catalog.tanks].sort((a, b) => a.title.localeCompare(b.title)) : []
  );

  function fmtMass(t: number) { return t < 10 ? t.toFixed(2) : t.toFixed(1); }

  // Asparagus default: enabled for launch (atm_to_vac) stages, off otherwise.
  // Landing stages should not have asparagus (drop boosters before landing).
  function defaultAsparagusFor(stage: StagePlan): boolean {
    if (stage.is_landing) return false;
    return stage.environment === 'atm_to_vac';
  }

  function toggleAsparagus(stage: StagePlan) {
    const current = allowAsparagusByIndex[stage.index] ?? defaultAsparagusFor(stage);
    allowAsparagusByIndex = { ...allowAsparagusByIndex, [stage.index]: !current };
    // Wipe candidates for this stage so they re-fetch.
    const next = { ...candidatesByIndex };
    delete next[stage.index];
    candidatesByIndex = next;
    // Wipe designs at and below this stage.
    const newDesigned = { ...designedByIndex };
    for (const s of topDown) {
      if (s.index <= stage.index) delete newDesigned[s.index];
    }
    designedByIndex = newDesigned;
  }

  // Layout description for an engine group. v1 only suggests count=1 for the
  // center stack, so this only fires for legacy / hand-built designs.
  function layoutDesc(engineId: string, count: number): string {
    if (count <= 1) return '';
    return `(×${count}, requires an engine plate or cluster mount)`;
  }

  // Diagnostic for a stage with no candidates.
  function noCandsHint(stage: StagePlan, payload: number): string {
    if (allowedEngines.size === 0) return 'No engines selected.';
    if (allowedTanks.size === 0 && stage.dv_required > 0) return 'No tanks selected.';
    const reasons: string[] = [];
    if (stage.dv_required > 4500) reasons.push('Required ΔV is high — consider splitting into more stages.');
    if (stage.twr_min >= 1 && stage.environment !== 'atm_to_vac') reasons.push(`TWR≥${stage.twr_min} in ${stage.body} gravity may need a larger engine.`);
    if (payload > 50) reasons.push(`Payload ${fmtMass(payload)}t is heavy — try unlocking bigger engines or splitting the stage.`);
    return reasons.length ? reasons.join(' ') : 'No engine + tank combination from your allowed parts can hit this stage\'s ΔV and TWR. Try enabling more parts or relaxing the mission ΔV.';
  }
</script>

<section class="hero">
  <p>
    Enter your final payload, pick a mission, optionally load unlocked parts from a save,
    and the app proposes the top-5 engine + tank combos for each stage. Add per-stage extra
    mass (decouplers, fairings, etc.) to keep numbers honest.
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
    <h2>1 · Mission</h2>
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
        Re-entry stage mass (t)
        <input type="number" min="0" step="0.1" bind:value={finalPayload} />
        <small class="field-hint">Capsule + parachute + heat shield + science. <strong>Don't include decouplers</strong> — those go in the per-stage field below.</small>
      </label>
      <label>
        Re-entry stage bottom caliber
        <select bind:value={finalCaliberM} onchange={() => (candidatesByIndex = {})}>
          {#each calibers as c}
            <option value={c.diameter_m}>{c.label}</option>
          {/each}
        </select>
        <small class="field-hint">Diameter where the re-entry stage bolts onto the rocket. 1.25m for a Mk1 pod.</small>
      </label>
      <button onclick={clearLegs} class="ghost">Clear all legs</button>
    </div>
    <p class="hint">{templates.find((t) => t.id === selectedTemplateId)?.description ?? ''}</p>
    <ol class="legs">
      {#each legs as leg, idx}
        <li class="leg">
          <span class="leg-num">{idx + 1}</span>
          <span class="leg-body">
            <strong>{leg.label || leg.id}</strong>
            <small>{leg.action} · {leg.body} · {leg.environment} · ΔV {leg.dv_required} m/s · TWR≥{leg.twr_min}</small>
          </span>
          <span class="leg-actions">
            <button class="tiny" onclick={() => moveLeg(idx, -1)} disabled={idx === 0}>↑</button>
            <button class="tiny" onclick={() => moveLeg(idx, 1)} disabled={idx === legs.length - 1}>↓</button>
            <button class="tiny" onclick={() => removeLeg(idx)}>×</button>
          </span>
        </li>
      {/each}
    </ol>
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

  <!-- ============= Optimizer weights ============= -->
  <section class="card compact">
    <h2>3 · Optimize for</h2>
    <div class="row">
      <label>Mass <input type="number" step="0.1" min="0" bind:value={weightMass} /></label>
      <label>Cost <input type="number" step="0.01" min="0" bind:value={weightCost} /></label>
      <label>Part count <input type="number" step="0.1" min="0" bind:value={weightParts} /></label>
      <button class="ghost" onclick={() => (candidatesByIndex = {})}>Re-rank</button>
    </div>
    <p class="hint">Lower-is-better composite score. Default: mass:1, cost:0.02, parts:0.5.</p>
  </section>

  <!-- ============= Design loop ============= -->
  <section class="card">
    <h2>4 · Design rocket (top-down)</h2>
    {#if topDown.length === 0}
      <p class="hint"><em>No propulsive stages — pick a mission template above.</em></p>
    {:else}
      {#each topDown as stage, i}
        {@const designed = designedByIndex[stage.index]}
        {@const payload = stagePayload(stage.index)}
        {@const cands = candidatesByIndex[stage.index] || []}
        {@const loading = loadingByIndex[stage.index]}
        {@const error = errorByIndex[stage.index]}
        {@const ready = !Number.isNaN(payload)}
        {@const extraMass = extraMassByIndex[stage.index] ?? 0}
        {@const aspDefault = defaultAsparagusFor(stage)}
        {@const aspOn = allowAsparagusByIndex[stage.index] ?? aspDefault}
        <div class="stage">
          <div class="stage-head">
            <strong>Stage {stage.index}</strong>
            <small>{stage.label}</small>
          </div>
          <div class="stage-stats">
            <span><b>ΔV req:</b> {stage.dv_required} m/s</span>
            <span><b>Env:</b> {stage.environment}</span>
            <span><b>Body:</b> {stage.body}</span>
            <span><b>TWR≥</b> {stage.twr_min}</span>
            <span><b>Top:</b> {stageTopCaliber(stage.index)}m</span>
            <span><b>Payload:</b> {ready ? `${fmtMass(payload)}t` : '—'}</span>
            <span class="extra-input">
              <label class="check-inline" title="Generate asparagus radial-booster variants. Recommended for launch stages.">
                <input type="checkbox" checked={aspOn} onchange={() => toggleAsparagus(stage)} />
                asparagus
              </label>
            </span>
            {#if stage.requires_throttle}
              <span class="throttle-badge" title="Stage covers a leg needing fine throttle control (land/dock/etc.) — SRBs excluded.">no-SRB</span>
            {/if}
            {#if stage.is_landing}
              <span class="landing-badge" title="Landing leg — tippy designs (height/diameter > 6) are rejected; > 3 are penalized.">landing</span>
            {/if}
            <span class="extra-input" title="Mass of the decoupler / fairing / structural adapter that connects this stage to the section above (the next-up stage or the re-entry stage). Stays with this stage when the section above separates.">
              <b>Decoupler above (t):</b>
              <input
                type="number"
                step="0.05"
                min="0"
                value={extraMass}
                onchange={(e) => onExtraMassChange(stage, parseFloat((e.target as HTMLInputElement).value) || 0)}
              />
              <small class="decoupler-hint">typical: 0.625m=0.02 · 1.25m=0.05 · 1.875m=0.075 · 2.5m=0.4 · 3.75m=0.4</small>
            </span>
          </div>
          {#if !ready}
            <p class="hint"><em>Pick a candidate for stage {topDown[i - 1]?.index} first.</em></p>
          {:else if designed}
            <div class="picked">
              <div>
                <strong>{designed.spec.engines[0].count}× {catalog.engines.find((e) => e.part_id === designed.spec.engines[0].engine_part_id)?.title}</strong>
                {#if designed.spec.tanks.length}
                  + {designed.spec.tanks.map((tg) => `${tg.count}× ${catalog!.tanks.find((t) => t.part_id === tg.tank_part_id)?.title}`).join(', ')}
                {/if}
              </div>
              <div class="picked-stats">
                ΔV {designed.evaluation.dv_m_s.toFixed(0)} m/s ·
                wet {fmtMass(designed.evaluation.wet_mass_t)}t ·
                TWR {designed.evaluation.twr_at_ignition.toFixed(2)} ·
                √{designed.evaluation.cost.toFixed(0)}
              </div>
              <button class="tiny ghost" onclick={() => unpickStage(stage)}>change</button>
            </div>
          {:else}
            <div class="cand-area">
              {#if loading}
                <p>Generating candidates…</p>
              {:else if error}
                <p class="error-inline">{error}</p>
              {:else if cands.length === 0 && !candidatesByIndex[stage.index]}
                <button onclick={() => fetchCandidatesFor(stage)}>Suggest engines</button>
              {:else if cands.length === 0}
                <div class="no-cands">
                  <strong>No viable candidates.</strong>
                  <p>{noCandsHint(stage, payload)}</p>
                  <button class="tiny" onclick={() => fetchCandidatesFor(stage)}>Try again</button>
                </div>
              {:else}
                <table class="cand-table">
                  <thead>
                    <tr>
                      <th>Engine</th><th>Stack (top→bottom)</th><th>ΔV</th><th>TWR</th><th>Wet</th><th>L×D</th><th>Cost</th><th></th>
                    </tr>
                  </thead>
                  <tbody>
                    {#each cands as c}
                      {@const eng = catalog.engines.find((e) => e.part_id === c.spec.engines[0].engine_part_id)}
                      {@const aspect = c.evaluation.aspect_ratio}
                      {@const tippy = stage.is_landing && aspect > 3}
                      {@const eg = c.spec.engines[0]}
                      {@const layoutNote = layoutDesc(eg.engine_part_id, eg.count)}
                      <tr class:tippy>
                        <td>
                          {eg.count}× {eng?.title ?? eg.engine_part_id}
                          {#if layoutNote}<small> {layoutNote}</small>{/if}
                        </td>
                        <td class="stack-cell">
                          {#if c.evaluation.stack && c.evaluation.stack.length}
                            {c.evaluation.stack
                              .filter((s) => s.kind !== 'payload')
                              .map((s) => `${s.count}× ${s.title}${s.kind === 'adapter' ? ' [adapter]' : ''}`)
                              .join(' → ')}
                          {:else if c.spec.tanks.length}
                            {c.spec.tanks.map((tg) => `${tg.count}× ${catalog!.tanks.find((t) => t.part_id === tg.tank_part_id)?.title ?? tg.tank_part_id}`).join(' → ')}
                          {:else}
                            —
                          {/if}
                          {#if c.spec.boosters && c.spec.boosters.length}
                            {#each c.spec.boosters as bp}
                              {@const beng = catalog.engines.find((e) => e.part_id === bp.engine_part_id)}
                              {@const isSrb = beng?.modes[0]?.engine_kind === 'SolidBooster' && bp.tanks.length === 0}
                              {@const mode = isSrb ? '(parallel-staged SRBs, all drop together)' : '(asparagus crossfeed: outer pair feeds center, drops when empty)'}
                              <div class="boosters-line">
                                ⊥ {bp.pair_count} radial pair{bp.pair_count > 1 ? 's' : ''} of <strong>{beng?.title ?? bp.engine_part_id}</strong>
                                {#if bp.tanks.length}
                                  + {bp.tanks.map((tg) => `${tg.count}× ${catalog!.tanks.find((t) => t.part_id === tg.tank_part_id)?.title ?? tg.tank_part_id}`).join(', ')}
                                {/if}
                                {mode}
                              </div>
                            {/each}
                          {/if}
                        </td>
                        <td>{c.evaluation.dv_m_s.toFixed(0)}</td>
                        <td>{c.evaluation.twr_at_ignition.toFixed(2)}</td>
                        <td>{fmtMass(c.evaluation.wet_mass_t)}t</td>
                        <td title="length × widest diameter (aspect ratio)">
                          {c.evaluation.length_m.toFixed(1)}m × {Math.max(c.evaluation.top_diameter_m, c.evaluation.bottom_diameter_m).toFixed(2)}m
                          <small>({aspect.toFixed(1)})</small>
                        </td>
                        <td>√{c.evaluation.cost.toFixed(0)}</td>
                        <td><button class="tiny" onclick={() => pickCandidate(stage, c)}>use</button></td>
                      </tr>
                    {/each}
                  </tbody>
                </table>
              {/if}
            </div>
          {/if}
        </div>
      {/each}
    {/if}
  </section>

  <!-- ============= Totals ============= -->
  {#if totals().stagesDesigned > 0}
    <section class="card totals">
      <h2>Rocket totals</h2>
      <div class="row totals-row">
        <span><b>Stages designed:</b> {totals().stagesDesigned} / {topDown.length}</span>
        <span><b>Total launch mass:</b> {fmtMass(totals().mass)} t</span>
        <span><b>Total ΔV:</b> {totals().dv.toFixed(0)} m/s</span>
        <span><b>Total cost:</b> √{totals().cost.toFixed(0)}</span>
      </div>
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
  .card.compact { padding: 0.75rem 1.25rem; }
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
  .stage-head { display: flex; justify-content: space-between; align-items: baseline; }
  .stage-stats {
    display: flex; flex-wrap: wrap; gap: 0.75rem 1.25rem;
    font-size: 0.85rem; color: #8b949e; margin: 0.5rem 0;
    align-items: baseline;
  }
  .stage-stats b { color: #c9d1d9; font-weight: 500; }
  .extra-input { display: inline-flex; align-items: baseline; gap: 0.4rem; flex-wrap: wrap; }
  .extra-input input { width: 80px; margin: 0; padding: 0.15rem 0.35rem; }
  .decoupler-hint { color: #6e7681; font-size: 0.72rem; }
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
  tr.tippy td { background: #2d1f1f33; }
  tr.tippy td:nth-child(6) { color: #f0c674; }
  .stack-cell { font-size: 0.78rem; color: #c9d1d9; }
  .stack-cell, .cand-table small { font-variant-numeric: tabular-nums; }
  .boosters-line {
    margin-top: 0.25rem; padding: 0.2rem 0.4rem;
    background: #1a2436; border-left: 2px solid #4a87d6;
    color: #b3d9ff; font-size: 0.78rem;
  }
  .check-inline { display: inline-flex; align-items: center; gap: 0.25rem; font-size: 0.85rem; }
  .check-inline input { width: auto; margin: 0; }
  .picked {
    background: #0f2416; border: 1px solid #1d4928;
    border-radius: 4px; padding: 0.5rem 0.75rem;
    display: flex; justify-content: space-between; align-items: center; gap: 1rem;
  }
  .picked-stats { font-size: 0.85rem; color: #8b949e; font-variant-numeric: tabular-nums; }
  .cand-table { width: 100%; border-collapse: collapse; font-size: 0.85rem; margin-top: 0.5rem; }
  .cand-table th, .cand-table td {
    text-align: left; padding: 0.35rem 0.4rem;
    border-bottom: 1px solid #21262d;
    font-variant-numeric: tabular-nums;
  }
  .cand-table th { color: #6e7681; font-weight: 400; }
  .cand-table tr:hover td { background: #161b22; }
  .no-cands {
    background: #2d1f1f; border: 1px solid #6f1c1c; border-radius: 4px;
    padding: 0.6rem 0.85rem; color: #f0c674;
  }
  .no-cands strong { color: #ffb4b4; }
  .totals { background: #0a1a2e; border-color: #1f3855; }
  .totals-row span { color: #c9d1d9; font-size: 0.95rem; }
  .totals-row b { color: #f0f6fc; }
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
