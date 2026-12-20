<script lang="ts">
  /** The server's actual BibTeX diff is the only confirmation surface for file writes. */
  import { onMount } from "svelte";
  import X from "@lucide/svelte/icons/x";
  import { fieldCount, undoFor } from "./review.ts";
  import type { Command, Entry, Review } from "./api.ts";

  let { review, results, command, diff, onconfirm, onclose }: {
    review: Review;
    results: Entry[];
    command: Command;
    diff: string;
    onconfirm: () => void;
    onclose: () => void;
  } = $props();

  let dialog: HTMLDialogElement;
  let changes = $state<HTMLPreElement>();
  const restoring = $derived("restores" in command);
  const targets = $derived("restores" in command ? command.restores : undoFor(command).restores);
  const visible = $derived(new Set(results.map((entry) => entry.key)));
  const hidden = $derived(targets.filter((item) => !visible.has(item.entry_key)));

  onMount(() => {
    dialog.showModal();
    changes?.focus();
  });
</script>

<dialog id="preview" bind:this={dialog} aria-labelledby="preview-title" onclose={onclose}>
  <div class="row">
    <h2 id="preview-title">{restoring ? "Restore original fields" : "Review BibTeX changes"}</h2>
    <button type="button" class="icon" aria-label="Close preview" onclick={() => dialog.close()}><X size={17}/></button>
  </div>
  <p>{fieldCount(targets)}{#if hidden.length}<strong class="amber"> · {fieldCount(hidden)} outside these results</strong>{/if}</p>
  <div class="destination">
    <strong>{review.in_place ? "Writes to the original file" : "Writes to a separate file"}</strong>
    <code>{review.destination}</code>
  </div>
  {#if diff}
    <pre bind:this={changes} tabindex="-1" aria-label="BibTeX diff">{#each diff.split(/(?<=\n)/u) as line}<span
      class={{ addition: line.startsWith("+"), deletion: line.startsWith("-"), hunk: line.startsWith("@@") }}>{line}</span>{/each}</pre>
  {:else}
    <p>The destination already matches these changes.</p>
  {/if}
  <div class="actions">
    <button type="button" onclick={() => dialog.close()}>Cancel</button>
    <button type="button" id="confirm-write" class="primary" onclick={onconfirm}>
      {restoring ? "Confirm restore" : "Confirm save"}
    </button>
  </div>
</dialog>
