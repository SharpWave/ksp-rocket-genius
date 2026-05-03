<script lang="ts">
  import type { StageEvaluation } from '$lib/api';

  interface Props {
    evaluation: StageEvaluation | null;
    /** True while a new /api/evaluate call is in flight; the stale values stay
        visible but get a faded look so the user knows numbers may shift. */
    loading?: boolean;
    /** Optional ΔV target (sum of claimed legs) for ✓/short status. */
    claimedDv?: number;
    /** Required minimum TWR — if evaluation falls short, flag it. */
    twrMin?: number;
  }

  let { evaluation, loading = false, claimedDv = 0, twrMin = 0 }: Props = $props();

  function fmtMass(t: number) { return t < 10 ? t.toFixed(2) : t.toFixed(1); }
  let dvOk = $derived(evaluation && claimedDv > 0 ? evaluation.dv_m_s >= claimedDv * 0.999 : true);
  let twrOk = $derived(evaluation && twrMin > 0 ? evaluation.twr_at_ignition >= twrMin : true);
</script>

<div class="live-stats" class:loading>
  {#if !evaluation}
    <span class="empty"><em>Pick an engine + at least one tank to see ΔV.</em></span>
  {:else}
    <span class="stat" class:bad={!dvOk}>
      <b>ΔV:</b> {evaluation.dv_m_s.toFixed(0)} m/s
      {#if claimedDv > 0}
        <small class="margin">/ {claimedDv.toFixed(0)} claimed</small>
      {/if}
    </span>
    <span class="stat"><b>Wet:</b> {fmtMass(evaluation.wet_mass_t)} t</span>
    <span class="stat" class:bad={!twrOk}>
      <b>TWR:</b> {evaluation.twr_at_ignition.toFixed(2)}
      {#if twrMin > 0}<small class="margin">≥ {twrMin}</small>{/if}
    </span>
    <span class="stat"><b>L×D:</b> {evaluation.length_m.toFixed(1)}m × {Math.max(evaluation.top_diameter_m, evaluation.bottom_diameter_m).toFixed(2)}m <small>({evaluation.aspect_ratio.toFixed(1)})</small></span>
    <span class="stat"><b>Cost:</b> √{evaluation.cost.toFixed(0)}</span>
    <span class="stat"><b>Burn:</b> {evaluation.burn_time_s.toFixed(0)}s</span>
  {/if}
</div>

<style>
  .live-stats {
    display: flex; flex-wrap: wrap; gap: 0.5rem 1.25rem;
    padding: 0.5rem 0.75rem;
    background: #0a1a2e; border: 1px solid #1f3855; border-radius: 4px;
    font-size: 0.9rem; color: #c9d1d9;
    transition: opacity 0.2s;
    font-variant-numeric: tabular-nums;
  }
  .live-stats.loading { opacity: 0.55; }
  .stat b { color: #f0f6fc; font-weight: 500; margin-right: 0.25rem; }
  .stat.bad b, .stat.bad { color: #ffb4b4; }
  .stat .margin { color: #6e7681; font-size: 0.78rem; margin-left: 0.25rem; }
  .empty { color: #6e7681; font-size: 0.9rem; }
</style>
