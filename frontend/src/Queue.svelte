<script lang="ts">
  /** Show the scope of each queue action before the user chooses it. */
  import Save from "@lucide/svelte/icons/save";
  import { fieldCount, queueScope, type Fill } from "./review.ts";
  import type { Entry } from "./api.ts";

  let { results, fills, queue, stage, locked, busy, show, clear, save }: {
    results: Entry[];
    fills: Fill[];
    queue: Fill[];
    stage: (fills: Fill[]) => void;
    locked: boolean;
    busy: boolean;
    show: () => void;
    clear: () => void;
    save: () => void;
  } = $props();

  const scope = $derived(queueScope(results, fills, queue));
</script>

<section id="queue" aria-label="Queue eligible missing fields">
  <button type="button" id="stage-results" disabled={locked || !scope.available.length}
    title={`Queue eligible fills in these results · ${fieldCount(scope.available)}`}
    onclick={() => stage(scope.available)}>
    Queue results <span class="number">{scope.available.length} {scope.available.length === 1 ? "field" : "fields"}</span>
  </button>
  <button type="button" id="stage-all" disabled={locked || !fills.length}
    title={`Queue eligible fills across the entire bibliography · ${fieldCount(fills)}`}
    onclick={() => stage(fills)}>
    Queue all <span class="number">{fills.length} {fills.length === 1 ? "field" : "fields"}</span>
  </button>
  {#if queue.length}
    <div class="queue-summary">
      <span role="status">
        {fieldCount(queue)} queued{#if scope.hidden.length}<span class="amber"> · {scope.hidden.length} hidden {scope.hidden.length === 1 ? "field" : "fields"}</span>{/if}
      </span>
      <button type="button" onclick={show}>Show all queued</button>
      <button type="button" disabled={busy} onclick={clear}>Clear queue</button>
    </div>
  {:else}
    <span class="queue-help">Only confirmed missing fields can be queued.</span>
  {/if}
  <button type="button" id="save-batch" class="primary" disabled={locked || !queue.length}
    title="Preview all queued fields, including hidden ones, before saving" onclick={save}>
    <Save size={15} /> Save queued <span class="number">{queue.length} {queue.length === 1 ? "field" : "fields"}</span>
  </button>
</section>
