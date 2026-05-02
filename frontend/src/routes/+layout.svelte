<script lang="ts">
  let { children } = $props();
</script>

<main>
  <h1>KSP Rocket Genius</h1>
  {@render children()}
</main>

<style>
  :global(body) {
    margin: 0;
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: #0e1116;
    color: #e6edf3;
  }
  main {
    max-width: 960px;
    margin: 0 auto;
    padding: 2rem 1rem 4rem;
  }
  h1 {
    font-size: 1.5rem;
    border-bottom: 1px solid #2d333b;
    padding-bottom: 0.5rem;
  }
</style>
