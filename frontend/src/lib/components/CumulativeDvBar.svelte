<script lang="ts">
  interface Props {
    cumulativeDv: number;
    confirmedStageCount: number;
    /** Optional ΔV target the user is shooting for. When set, shows a progress bar. */
    targetDv?: number | null;
  }

  let { cumulativeDv, confirmedStageCount, targetDv = null }: Props = $props();

  let progressPct = $derived(
    targetDv != null && targetDv > 0
      ? Math.min(100, (cumulativeDv / targetDv) * 100)
      : 0,
  );
  let metTarget = $derived(targetDv != null && cumulativeDv >= targetDv);
</script>

<div class="dv-bar" class:met={metTarget}>
  <div class="numbers">
    <span class="cum">
      Cumulative ΔV:
      <strong>{cumulativeDv.toFixed(0)}</strong>
      <small>m/s</small>
    </span>
    <span class="stages">
      across <strong>{confirmedStageCount}</strong>
      confirmed {confirmedStageCount === 1 ? 'stage' : 'stages'}
    </span>
    {#if targetDv != null && targetDv > 0}
      <span class="target">
        Target: <strong>{targetDv.toFixed(0)}</strong> m/s
        {#if metTarget}<span class="check">✓</span>{/if}
      </span>
    {/if}
  </div>

  {#if targetDv != null && targetDv > 0}
    <div class="track">
      <div class="fill" style:width="{progressPct}%"></div>
    </div>
  {/if}
</div>

<style>
  .dv-bar {
    padding: 0.5rem 0.75rem; background: #0d1117;
    border: 1px solid #2d333b; border-radius: 4px;
  }
  .dv-bar.met { border-color: #238636; }
  .numbers {
    display: flex; gap: 1.5rem; flex-wrap: wrap; align-items: baseline;
    font-size: 0.85rem; color: #8b949e;
  }
  .numbers strong { color: #e6edf3; font-size: 1rem; font-variant-numeric: tabular-nums; }
  .numbers small { color: #6e7681; font-size: 0.7rem; }
  .check { color: #56d364; margin-left: 0.3rem; font-weight: 700; }
  .track {
    margin-top: 0.4rem; height: 6px;
    background: #161b22; border-radius: 3px; overflow: hidden;
  }
  .fill {
    height: 100%; background: #1f6feb; border-radius: 3px;
    transition: width 200ms ease;
  }
  .dv-bar.met .fill { background: #238636; }
</style>
