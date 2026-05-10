<script lang="ts">
  import { tankWetMass, type CaliberOption, type PartCatalog, type Tank, type TankGroup } from '$lib/api';
  import { partMatchesCaliber } from '$lib/calibers';

  interface Props {
    tankGroups: TankGroup[];
    catalog: PartCatalog;
    calibers: CaliberOption[];
    allowedTanks: Set<string>;
    /** Default caliber for the "add tank" form — usually engine's caliber. */
    defaultCaliberM: number;
    /** Notify parent of tank-stack mutations so it can re-evaluate. */
    onChange: (next: TankGroup[]) => void;
    /** Optional: fuel-wet mass the engine sweep said the stage needs. When
     *  present, the editor shows a delta indicator vs the sum of the picked
     *  tanks' wet masses. Pass `null` to hide. */
    fuelWetTarget?: number | null;
  }

  let {
    tankGroups,
    catalog,
    calibers,
    allowedTanks,
    defaultCaliberM,
    onChange,
    fuelWetTarget = null,
  }: Props = $props();

  // Sum of wet masses of the picked tanks (compares directly against the
  // engine sweep's `fuel_wet_t` target).
  let pickedWet = $derived.by(() => {
    let m = 0;
    for (const g of tankGroups) {
      const t = catalog.tanks.find((x) => x.part_id === g.tank_part_id);
      if (t) m += g.count * tankWetMass(t, catalog.densities);
    }
    return m;
  });
  let targetDelta = $derived(
    fuelWetTarget != null ? pickedWet - fuelWetTarget : 0,
  );

  // Form-only state. Initialized to 0 then set by the effect below so we
  // don't capture the prop value at mount time only.
  let addCaliberM = $state(0);
  let addTankPartId = $state('');

  // When defaultCaliberM changes (e.g. user picks a different engine), reset
  // the form caliber so the picker shows tanks matching the new caliber.
  $effect(() => {
    addCaliberM = defaultCaliberM;
  });

  function fmtMass(t: number) { return t < 10 ? t.toFixed(2) : t.toFixed(1); }

  function tanksForCaliber(c: number): Tank[] {
    return catalog.tanks
      .filter((t) => allowedTanks.has(t.part_id) && partMatchesCaliber(t.bulkhead_profiles, c))
      .sort((a, b) => a.dry_mass_t - b.dry_mass_t);
  }

  let availableForAdd = $derived(tanksForCaliber(addCaliberM));

  function commit(next: TankGroup[]) {
    // Drop empty/zero-count entries on the way out.
    onChange(next.filter((g) => g.count > 0));
  }

  function incGroup(idx: number) {
    const next = tankGroups.map((g, i) => (i === idx ? { ...g, count: g.count + 1 } : g));
    commit(next);
  }
  function decGroup(idx: number) {
    const next = tankGroups.map((g, i) => (i === idx ? { ...g, count: Math.max(0, g.count - 1) } : g));
    commit(next);
  }
  function removeGroup(idx: number) {
    commit(tankGroups.filter((_, i) => i !== idx));
  }
  function addTank() {
    if (!addTankPartId) return;
    // If the group already exists, increment its count instead of adding a duplicate.
    const existingIdx = tankGroups.findIndex((g) => g.tank_part_id === addTankPartId);
    if (existingIdx >= 0) {
      incGroup(existingIdx);
    } else {
      commit([...tankGroups, { tank_part_id: addTankPartId, count: 1 }]);
    }
  }
</script>

<div class="tank-editor">
  <div class="tank-list">
    {#if tankGroups.length === 0}
      <p class="tank-empty"><em>No tanks — pick one below to start dialing in ΔV.</em></p>
    {:else}
      {#each tankGroups as g, i (g.tank_part_id)}
        {@const tank = catalog.tanks.find((t) => t.part_id === g.tank_part_id)}
        <div class="tank-row">
          <span class="tank-name">
            <strong>{tank?.title ?? g.tank_part_id}</strong>
            {#if tank}<small>{fmtMass(tank.dry_mass_t)}t dry</small>{/if}
          </span>
          <span class="tank-count-controls">
            <button class="tiny" onclick={() => decGroup(i)} disabled={g.count <= 1}>−</button>
            <span class="tank-count">{g.count}</span>
            <button class="tiny" onclick={() => incGroup(i)}>+</button>
            <button class="tiny ghost" title="remove this tank type" onclick={() => removeGroup(i)}>×</button>
          </span>
        </div>
      {/each}
    {/if}
  </div>

  <div class="tank-add-form">
    <label>
      Caliber
      <select bind:value={addCaliberM}>
        {#each calibers as c}
          <option value={c.diameter_m}>{c.label}</option>
        {/each}
      </select>
    </label>
    <label>
      Tank type
      <select bind:value={addTankPartId}>
        <option value="">— pick a tank —</option>
        {#each availableForAdd as t}
          <option value={t.part_id}>{t.title} ({fmtMass(t.dry_mass_t)}t dry)</option>
        {/each}
      </select>
    </label>
    <button onclick={addTank} disabled={!addTankPartId}>+ Add tank</button>
  </div>
  {#if availableForAdd.length === 0}
    <p class="tank-hint">No tanks at {addCaliberM}m available — try another caliber or unlock more parts in section 2.</p>
  {/if}

  {#if fuelWetTarget != null}
    {@const overshoot = targetDelta > 0.05}
    {@const undershoot = targetDelta < -0.05}
    <div class="fuel-target" class:over={overshoot} class:under={undershoot} class:onpoint={!overshoot && !undershoot}>
      <span>Tank wet picked: <strong>{pickedWet.toFixed(2)}t</strong></span>
      <span>Target (TWR-pinned): <strong>{fuelWetTarget.toFixed(2)}t</strong></span>
      <span>Δ: <strong>{targetDelta >= 0 ? '+' : ''}{targetDelta.toFixed(2)}t</strong></span>
    </div>
  {/if}
</div>

<style>
  .tank-editor {
    margin: 0.5rem 0; padding: 0.6rem 0.75rem;
    background: #0d1117; border: 1px solid #2d333b; border-radius: 4px;
  }
  .tank-list { margin-bottom: 0.6rem; }
  .tank-empty { color: #6e7681; font-size: 0.85rem; margin: 0.25rem 0; }
  .tank-row {
    display: flex; align-items: center; justify-content: space-between;
    gap: 0.75rem; padding: 0.3rem 0; border-bottom: 1px solid #21262d;
  }
  .tank-row:last-child { border-bottom: none; }
  .tank-name { display: flex; align-items: baseline; gap: 0.5rem; }
  .tank-name strong { color: #e6edf3; font-size: 0.9rem; }
  .tank-name small { color: #6e7681; font-size: 0.78rem; }
  .tank-count-controls {
    display: inline-flex; align-items: center; gap: 0.3rem;
    font-variant-numeric: tabular-nums;
  }
  .tank-count {
    min-width: 1.5rem; text-align: center; color: #c9d1d9;
    font-weight: 500;
  }
  .tank-add-form {
    display: flex; gap: 0.6rem; align-items: end;
    padding-top: 0.5rem; border-top: 1px solid #21262d;
  }
  .tank-add-form label { font-size: 0.78rem; color: #8b949e; flex: 1; }
  .tank-add-form select {
    width: 100%; background: #0d1117; color: #e6edf3;
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.3rem 0.45rem; font: inherit; margin-top: 0.2rem;
  }
  .tank-hint { color: #6e7681; font-size: 0.78rem; margin: 0.4rem 0 0; }
  button {
    background: #1f6feb; color: #fff; border: none; border-radius: 4px;
    padding: 0.4rem 0.75rem; font: inherit; cursor: pointer;
  }
  button:hover { background: #388bfd; }
  button.ghost { background: transparent; border: 1px solid #2d333b; color: #8b949e; }
  button.ghost:hover { color: #e6edf3; border-color: #6e7681; }
  button.tiny { padding: 0.15rem 0.45rem; font-size: 0.78rem; }
  button:disabled { opacity: 0.4; cursor: not-allowed; }
  .fuel-target {
    margin-top: 0.5rem; padding: 0.4rem 0.6rem;
    border: 1px solid #2d333b; border-radius: 4px;
    display: flex; gap: 1.25rem; flex-wrap: wrap;
    font-size: 0.82rem; color: #c9d1d9;
    font-variant-numeric: tabular-nums;
  }
  .fuel-target.onpoint { border-color: #238636; background: #0f1d12; }
  .fuel-target.under   { border-color: #9e6a03; background: #1d150c; }
  .fuel-target.over    { border-color: #b62324; background: #1d0d0d; }
  .fuel-target strong  { color: #e6edf3; }
</style>
