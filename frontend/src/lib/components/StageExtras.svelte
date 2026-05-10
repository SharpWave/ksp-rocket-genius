<script lang="ts">
  interface Props {
    decouplerMass: number;
    customHardwareMass: number;
    onChange: (next: { decoupler_mass_t: number; custom_hardware_mass_t: number }) => void;
  }

  let { decouplerMass, customHardwareMass, onChange }: Props = $props();

  // Local form state, seeded from the parent. The $effect blocks resync when
  // the props change (e.g. stage swap, undo). Reading the prop *inside* the
  // effect captures the live value, avoiding the state-init-only warning.
  let dec = $state(0);
  let hw = $state(0);
  $effect(() => { dec = decouplerMass; });
  $effect(() => { hw = customHardwareMass; });

  function commit() {
    onChange({
      decoupler_mass_t: Math.max(0, Number(dec) || 0),
      custom_hardware_mass_t: Math.max(0, Number(hw) || 0),
    });
  }

  let total = $derived((Number(dec) || 0) + (Number(hw) || 0));
</script>

<div class="stage-extras">
  <h4>Inter-stage extras (added to the next stage's payload)</h4>
  <div class="row">
    <label>
      Decoupler (t)
      <input type="number" min="0" step="0.001" bind:value={dec} onblur={commit} />
    </label>
    <label>
      Custom hardware (t)
      <small>panels, batteries, fairings…</small>
      <input type="number" min="0" step="0.001" bind:value={hw} onblur={commit} />
    </label>
    <span class="total">Total: <strong>{total.toFixed(3)}t</strong></span>
  </div>
</div>

<style>
  .stage-extras {
    padding: 0.5rem 0.75rem;
    background: #0d1117; border: 1px solid #2d333b; border-radius: 4px;
  }
  h4 {
    margin: 0 0 0.4rem; font-size: 0.78rem;
    color: #8b949e; letter-spacing: 0.04em; text-transform: uppercase;
  }
  .row {
    display: grid; grid-template-columns: 1fr 1.4fr auto;
    gap: 0.75rem; align-items: end;
  }
  label {
    display: flex; flex-direction: column; gap: 0.15rem;
    font-size: 0.78rem; color: #8b949e;
  }
  label small { color: #6e7681; font-size: 0.72rem; }
  input {
    background: #0d1117; color: #e6edf3;
    border: 1px solid #2d333b; border-radius: 4px;
    padding: 0.3rem 0.45rem; font: inherit; width: 100%;
  }
  .total {
    color: #c9d1d9; font-size: 0.85rem;
    font-variant-numeric: tabular-nums; padding-bottom: 0.35rem;
  }
  strong { color: #e6edf3; }
</style>
