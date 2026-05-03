<script lang="ts">
  import type { Leg } from '$lib/api';
  import { NON_PROPULSIVE_ACTIONS } from '$lib/designed_stages';

  interface Props {
    legs: Leg[];
    claimedLegIds: string[];
    /** Leg ids claimed by other stages (rendered disabled). */
    claimedByOthers: Set<string>;
    /** Actual ΔV this stage's design produces. */
    coveredDv: number;
    onToggle: (legId: string) => void;
    onAutoFill: () => void;
  }

  let { legs, claimedLegIds, claimedByOthers, coveredDv, onToggle, onAutoFill }: Props = $props();

  let propulsive = $derived(
    legs.filter((l) => l.dv_required > 0 && !NON_PROPULSIVE_ACTIONS.has(l.action))
  );
  let claimedSet = $derived(new Set(claimedLegIds));
  let claimedDv = $derived(
    propulsive.filter((l) => claimedSet.has(l.id)).reduce((s, l) => s + l.dv_required, 0)
  );
  let margin = $derived(coveredDv - claimedDv);
  let dvOk = $derived(margin >= -0.5);
</script>

<div class="coverage">
  <div class="coverage-header">
    <strong>Coverage (claim from latest leg backward)</strong>
    <button class="tiny ghost" type="button" onclick={onAutoFill} title="Auto-claim the latest unclaimed legs that fit within this stage's ΔV.">auto-fill</button>
  </div>
  <ul class="coverage-list">
    {#each [...propulsive].reverse() as leg (leg.id)}
      {@const claimedByMe = claimedSet.has(leg.id)}
      {@const otherStage = !claimedByMe && claimedByOthers.has(leg.id)}
      <li class="coverage-row" class:other={otherStage}>
        <label>
          <input
            type="checkbox"
            checked={claimedByMe}
            disabled={otherStage}
            onchange={() => onToggle(leg.id)}
          />
          <span class="leg-label">{leg.label || leg.id}</span>
          <small class="leg-dv">{leg.dv_required} m/s</small>
          {#if otherStage}<small class="claim-tag">claimed by another stage</small>{/if}
        </label>
      </li>
    {/each}
    {#if propulsive.length === 0}
      <li class="empty"><em>No propulsive legs in trip yet.</em></li>
    {/if}
  </ul>
  <div class="coverage-footer" class:bad={!dvOk}>
    Claimed <b>{claimedDv.toFixed(0)} m/s</b> · Covered <b>{coveredDv.toFixed(0)} m/s</b> ·
    {#if dvOk}
      <span class="ok">margin +{margin.toFixed(0)} m/s</span>
    {:else}
      <span class="short">short {(-margin).toFixed(0)} m/s — add tanks or release a leg</span>
    {/if}
  </div>
</div>

<style>
  .coverage {
    margin: 0.5rem 0; padding: 0.5rem 0.75rem;
    background: #0d1117; border: 1px solid #2d333b; border-radius: 4px;
  }
  .coverage-header {
    display: flex; justify-content: space-between; align-items: baseline;
    margin-bottom: 0.4rem;
  }
  .coverage-header strong { color: #c9d1d9; font-size: 0.85rem; }
  .coverage-list { list-style: none; margin: 0; padding: 0; }
  .coverage-row { padding: 0.18rem 0; border-bottom: 1px dashed #21262d; }
  .coverage-row:last-child { border-bottom: none; }
  .coverage-row label {
    display: flex; align-items: center; gap: 0.5rem;
    font-size: 0.85rem; cursor: pointer;
  }
  .coverage-row.other label { cursor: not-allowed; opacity: 0.55; }
  .coverage-row input { width: auto; margin: 0; }
  .leg-label { color: #e6edf3; flex: 1; }
  .leg-dv { color: #8b949e; font-variant-numeric: tabular-nums; }
  .claim-tag { color: #6e7681; font-style: italic; font-size: 0.75rem; }
  .coverage-footer {
    margin-top: 0.4rem; padding-top: 0.4rem;
    border-top: 1px solid #21262d;
    font-size: 0.85rem; color: #c9d1d9;
    font-variant-numeric: tabular-nums;
  }
  .coverage-footer b { color: #f0f6fc; font-weight: 500; }
  .coverage-footer .ok { color: #7dd87d; }
  .coverage-footer .short { color: #ffb4b4; }
  .empty { color: #6e7681; font-size: 0.85rem; padding: 0.4rem 0; }
  button.tiny { padding: 0.15rem 0.5rem; font-size: 0.78rem; }
  button.ghost {
    background: transparent; border: 1px solid #2d333b; color: #8b949e;
    border-radius: 4px; cursor: pointer;
  }
  button.ghost:hover { color: #e6edf3; border-color: #6e7681; }
</style>
