<script lang="ts">
  import type { ConfigClass, EngineEfficiencyDTO, EngineSweepResponse, HybridEfficiencyDTO } from '$lib/api';

  interface Props {
    sweep: EngineSweepResponse | null;
    /** When non-null, highlights the matching row across all single-engine classes. */
    pickedEnginePartId?: string | null;
    /** When non-null, highlights the matching hybrid row. */
    pickedHybridKey?: string | null;
    pickedClass?: ConfigClass | null;
    /** Disabled rows (greyed out, unclickable) — e.g. once a stage is confirmed. */
    disabled?: boolean;
    onPick: (cls: ConfigClass, row: EngineEfficiencyDTO) => void;
    onPickHybrid: (row: HybridEfficiencyDTO) => void;
  }

  let {
    sweep, pickedEnginePartId = null, pickedHybridKey = null,
    pickedClass = null, disabled = false, onPick, onPickHybrid
  }: Props = $props();

  const CLASS_LABELS: Record<Exclude<ConfigClass, 'hybrid'>, string> = {
    center_single: 'Center-only (single)',
    center_multi:  'Center-only (multi, plate)',
    radial_only:   'Radial-only (pairs)',
  };

  function nf(n: number, d = 1) { return n.toFixed(d); }

  function isPicked(cls: ConfigClass, row: EngineEfficiencyDTO): boolean {
    return pickedClass === cls && pickedEnginePartId === row.engine_part_id;
  }

  function hybridKey(row: HybridEfficiencyDTO): string {
    return `${row.center_engine_part_id}:${row.center_count}+${row.radial_engine_part_id}:${row.radial_count}`;
  }

  function isHybridPicked(row: HybridEfficiencyDTO): boolean {
    return pickedClass === 'hybrid' && pickedHybridKey === hybridKey(row);
  }

  function handlePick(cls: ConfigClass, row: EngineEfficiencyDTO) {
    if (disabled) return;
    onPick(cls, row);
  }

  function handlePickHybrid(row: HybridEfficiencyDTO) {
    if (disabled) return;
    onPickHybrid(row);
  }
</script>

<div class="class-table">
  {#if sweep == null}
    <p class="empty">Set payload, TWR, and mode above to see candidates.</p>
  {:else}
    {#each (['center_single', 'center_multi', 'radial_only'] as Exclude<ConfigClass, 'hybrid'>[]) as cls (cls)}
      {@const rows = sweep[cls]}
      <section class="class-block">
        <h4>{CLASS_LABELS[cls]}</h4>
        {#if rows.length === 0}
          <p class="empty">
            {#if cls === 'center_multi'}
              Pick an engine plate above to enable this class.
            {:else}
              No eligible engines under these constraints.
            {/if}
          </p>
        {:else}
          {@const showBodyTwr = rows.some((r) => r.twr_body_init != null)}
          {@const bodyName = rows.find((r) => r.body)?.body}
          <table>
            <thead>
              <tr>
                <th class="left">Engine</th>
                <th>×</th>
                <th>Eff</th>
                <th>ΔV (m/s)</th>
                <th>Fuel-wet (t)</th>
                <th>Tank-dry (t)</th>
                <th>Thrust (kN)</th>
                <th>ISP</th>
                <th>TWR(K)</th>
                {#if showBodyTwr}<th>TWR({bodyName})</th>{/if}
              </tr>
            </thead>
            <tbody>
              {#each rows as row (row.engine_part_id + ':' + row.count)}
                <tr
                  class:picked={isPicked(cls, row)}
                  class:disabled
                  onclick={() => handlePick(cls, row)}
                >
                  <td class="left">{row.engine_title}</td>
                  <td>{row.count}</td>
                  <td><strong>{nf(row.eff, 1)}</strong></td>
                  <td>{nf(row.dv, 0)}</td>
                  <td>{nf(row.fuel_wet_t, 2)}</td>
                  <td>{nf(row.tank_dry_t, 2)}</td>
                  <td>{nf(row.thrust_kn, 0)}</td>
                  <td>{nf(row.isp_s, 0)}</td>
                  <td class:bind={row.binding === 'kerbin' && showBodyTwr}>{nf(row.twr_kerbin_init, 2)}</td>
                  {#if showBodyTwr}
                    <td class:bind={row.binding === 'body'}>
                      {row.twr_body_init != null ? nf(row.twr_body_init, 2) : '—'}
                    </td>
                  {/if}
                </tr>
              {/each}
            </tbody>
          </table>
        {/if}
      </section>
    {/each}

    <!-- Hybrid (center + radial) — own table because of the dual-engine columns.
         Defaults to [] when the backend response is missing the field (older API). -->
    {@const hybridRows = sweep.hybrid ?? []}
    {@const showBodyTwrHybrid = hybridRows.some((r) => r.twr_body_init != null)}
    {@const bodyNameHybrid = hybridRows.find((r) => r.body)?.body}
    <section class="class-block">
      <h4>Hybrid (center + radial)</h4>
      {#if hybridRows.length === 0}
        <p class="empty">No viable hybrid combos under these constraints.</p>
      {:else}
        <table>
          <thead>
            <tr>
              <th class="left">Center</th>
              <th>×c</th>
              <th class="left">Radial</th>
              <th>×r</th>
              <th>Eff</th>
              <th>ΔV (m/s)</th>
              <th>Fuel-wet (t)</th>
              <th>Thrust (kN)</th>
              <th>ISP</th>
              <th>TWR(K)</th>
              {#if showBodyTwrHybrid}<th>TWR({bodyNameHybrid})</th>{/if}
            </tr>
          </thead>
          <tbody>
            {#each hybridRows as row (hybridKey(row))}
              <tr
                class:picked={isHybridPicked(row)}
                class:disabled
                onclick={() => handlePickHybrid(row)}
              >
                <td class="left">{row.center_engine_title}</td>
                <td>{row.center_count}</td>
                <td class="left">{row.radial_engine_title}</td>
                <td>{row.radial_count}</td>
                <td><strong>{nf(row.eff, 1)}</strong></td>
                <td>{nf(row.dv, 0)}</td>
                <td>{nf(row.fuel_wet_t, 2)}</td>
                <td>{nf(row.thrust_kn, 0)}</td>
                <td>{nf(row.isp_eff_s, 0)}</td>
                <td class:bind={row.binding === 'kerbin' && showBodyTwrHybrid}>{nf(row.twr_kerbin_init, 2)}</td>
                {#if showBodyTwrHybrid}
                  <td class:bind={row.binding === 'body'}>
                    {row.twr_body_init != null ? nf(row.twr_body_init, 2) : '—'}
                  </td>
                {/if}
              </tr>
            {/each}
          </tbody>
        </table>
      {/if}
    </section>
  {/if}
</div>

<style>
  .class-table { display: flex; flex-direction: column; gap: 0.75rem; }
  .class-block h4 {
    margin: 0 0 0.35rem; font-size: 0.85rem;
    color: #8b949e; letter-spacing: 0.04em; text-transform: uppercase;
  }
  .empty {
    margin: 0.25rem 0; padding: 0.5rem 0.75rem;
    color: #6e7681; font-size: 0.85rem; font-style: italic;
    border: 1px dashed #2d333b; border-radius: 4px;
  }
  table {
    width: 100%; border-collapse: collapse;
    font-size: 0.82rem; font-variant-numeric: tabular-nums;
    background: #0d1117; border: 1px solid #2d333b; border-radius: 4px;
    overflow: hidden;
  }
  th, td {
    padding: 0.35rem 0.55rem; text-align: right;
    border-bottom: 1px solid #21262d;
  }
  th { background: #161b22; color: #8b949e; font-weight: 500; }
  th.left, td.left { text-align: left; }
  tbody tr { cursor: pointer; transition: background 80ms; }
  tbody tr:hover { background: #161b22; }
  tbody tr.picked {
    background: #0d2d4a; outline: 1px solid #1f6feb;
  }
  tbody tr.disabled { cursor: default; opacity: 0.5; }
  tbody tr.disabled:hover { background: transparent; }
  tbody tr:last-child td { border-bottom: none; }
  strong { color: #e6edf3; }
  td.bind { color: #58a6ff; font-weight: 600; }
</style>
