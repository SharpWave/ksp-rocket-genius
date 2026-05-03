<script lang="ts">
  import type { MaxDvResponse, PartCatalog } from '$lib/api';

  export type CandSortKey = 'dv_desc' | 'efficiency_desc' | 'wet_asc' | 'cost_asc';

  interface Props {
    cands: MaxDvResponse[];
    catalog: PartCatalog;
    isLanding: boolean;
    sortKey?: CandSortKey;
    selectedEnginePartId?: string | null;
    onPick: (c: MaxDvResponse) => void;
  }

  let {
    cands,
    catalog,
    isLanding,
    sortKey = $bindable('dv_desc'),
    selectedEnginePartId = null,
    onPick,
  }: Props = $props();

  function sortCandidates(list: MaxDvResponse[]): MaxDvResponse[] {
    const c = [...list];
    switch (sortKey) {
      case 'dv_desc': return c.sort((a, b) => b.evaluation.dv_m_s - a.evaluation.dv_m_s);
      case 'efficiency_desc': return c.sort((a, b) => b.dv_per_wet - a.dv_per_wet);
      case 'wet_asc': return c.sort((a, b) => a.evaluation.wet_mass_t - b.evaluation.wet_mass_t);
      case 'cost_asc': return c.sort((a, b) => a.evaluation.cost - b.evaluation.cost);
    }
  }

  function fmtMass(t: number) { return t < 10 ? t.toFixed(2) : t.toFixed(1); }

  function layoutDesc(_engineId: string, count: number): string {
    if (count <= 1) return '';
    return `(×${count}, requires an engine plate or cluster mount)`;
  }
</script>

<table class="cand-table">
  <thead>
    <tr>
      <th>Engine</th>
      <th>Stack (top→bottom)</th>
      <th class="sortable" class:active={sortKey === 'dv_desc'} onclick={() => (sortKey = 'dv_desc')}>ΔV ↓</th>
      <th class="sortable" class:active={sortKey === 'efficiency_desc'} onclick={() => (sortKey = 'efficiency_desc')} title="ΔV per ton of wet mass — efficiency">ΔV/wet ↓</th>
      <th>TWR</th>
      <th class="sortable" class:active={sortKey === 'wet_asc'} onclick={() => (sortKey = 'wet_asc')}>Wet ↑</th>
      <th>L×D</th>
      <th class="sortable" class:active={sortKey === 'cost_asc'} onclick={() => (sortKey = 'cost_asc')}>Cost ↑</th>
      <th></th>
    </tr>
  </thead>
  <tbody>
    {#each sortCandidates(cands) as c}
      {@const eng = catalog.engines.find((e) => e.part_id === c.spec.engines[0].engine_part_id)}
      {@const aspect = c.evaluation.aspect_ratio}
      {@const tippy = isLanding && aspect > 3}
      {@const eg = c.spec.engines[0]}
      {@const layoutNote = layoutDesc(eg.engine_part_id, eg.count)}
      {@const isSelected = selectedEnginePartId === eg.engine_part_id}
      <tr class:tippy class:selected={isSelected}>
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
            {c.spec.tanks.map((tg) => `${tg.count}× ${catalog.tanks.find((t) => t.part_id === tg.tank_part_id)?.title ?? tg.tank_part_id}`).join(' → ')}
          {:else}
            —
          {/if}
          {#if c.spec.boosters && c.spec.boosters.length}
            {#each c.spec.boosters as bp}
              {@const beng = catalog.engines.find((e) => e.part_id === bp.engine_part_id)}
              {@const groupSize = bp.group_size ?? 2}
              {@const totalBoosters = bp.pair_count * groupSize}
              {@const isSrb = beng?.modes[0]?.engine_kind === 'SolidBooster' && bp.tanks.length === 0}
              {@const radialCount = bp.radial_count ?? 0}
              {@const radialEng = bp.radial_engine_part_id ? catalog.engines.find((e) => e.part_id === bp.radial_engine_part_id) : null}
              {@const layoutNote = bp.pair_count > 1
                ? (isSrb
                    ? `${bp.pair_count} groups of ${groupSize} drop together at burnout`
                    : `${bp.pair_count} groups of ${groupSize} (asparagus: outer group feeds center, drops when empty, repeat inward)`)
                : (isSrb
                    ? 'all drop together at burnout'
                    : 'asparagus crossfeed: feeds center, drops when empty')}
              <div class="boosters-line">
                ⊥ {totalBoosters}× radial <strong>{beng?.title ?? bp.engine_part_id}</strong>
                {#if bp.tanks.length}
                  + {bp.tanks.map((tg) => `${tg.count}× ${catalog.tanks.find((t) => t.part_id === tg.tank_part_id)?.title ?? tg.tank_part_id}`).join(', ')} each
                {/if}
                {#if radialCount > 0 && radialEng}
                  , each w/ {radialCount}× radial {radialEng.title}
                {/if}
                <small>({layoutNote})</small>
              </div>
            {/each}
          {/if}
        </td>
        <td>{c.evaluation.dv_m_s.toFixed(0)}</td>
        <td>{c.dv_per_wet.toFixed(0)}</td>
        <td>{c.evaluation.twr_at_ignition.toFixed(2)}</td>
        <td>{fmtMass(c.evaluation.wet_mass_t)}t</td>
        <td title="length × widest diameter (aspect ratio)">
          {c.evaluation.length_m.toFixed(1)}m × {Math.max(c.evaluation.top_diameter_m, c.evaluation.bottom_diameter_m).toFixed(2)}m
          <small>({aspect.toFixed(1)})</small>
        </td>
        <td>√{c.evaluation.cost.toFixed(0)}</td>
        <td><button class="tiny" onclick={() => onPick(c)}>use</button></td>
      </tr>
    {/each}
  </tbody>
</table>

<style>
  .cand-table { width: 100%; border-collapse: collapse; font-size: 0.85rem; margin-top: 0.5rem; }
  .cand-table th, .cand-table td {
    text-align: left; padding: 0.35rem 0.4rem;
    border-bottom: 1px solid #21262d;
    font-variant-numeric: tabular-nums;
  }
  .cand-table th { color: #6e7681; font-weight: 400; }
  .cand-table th.sortable { cursor: pointer; user-select: none; }
  .cand-table th.sortable:hover { color: #c9d1d9; }
  .cand-table th.sortable.active { color: #4a87d6; font-weight: 600; }
  .cand-table tr:hover td { background: #161b22; }
  tr.tippy td { background: #2d1f1f33; }
  tr.tippy td:nth-child(6) { color: #f0c674; }
  tr.selected td { background: #1f3855aa; }
  .stack-cell { font-size: 0.78rem; color: #c9d1d9; }
  .stack-cell, .cand-table small { font-variant-numeric: tabular-nums; }
  .boosters-line {
    margin-top: 0.25rem; padding: 0.2rem 0.4rem;
    background: #1a2436; border-left: 2px solid #4a87d6;
    color: #b3d9ff; font-size: 0.78rem;
  }
  button {
    background: #1f6feb; color: #fff; border: none; border-radius: 4px;
    padding: 0.45rem 0.85rem; font: inherit; cursor: pointer;
  }
  button:hover { background: #388bfd; }
  button.tiny { padding: 0.15rem 0.45rem; font-size: 0.78rem; }
</style>
