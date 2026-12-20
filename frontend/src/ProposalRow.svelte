<script lang="ts">
  /** A proposed edit keeps its original value and exact source visible through save and restore. */
  import type { Detail, Proposal, Command } from "./api.ts";
  import type { Fill } from "./review.ts";

  let { field, options, detail, locked, busy, edit, stage, undo, queued, fill, selection, choose }: {
    field: string;
    options: Proposal[];
    detail: Detail;
    locked: boolean;
    busy: boolean;
    edit: (command: Command, message: string) => Promise<void>;
    stage: (items: Fill[]) => void;
    undo: (item: Fill) => void;
    queued?: Fill;
    fill?: Fill;
    selection?: Proposal;
    choose: (choice: Proposal) => void;
  } = $props();

  const saved = $derived(Object.hasOwn(detail.applied, field));
  const rejected = $derived(detail.rejected.includes(field));
  const source = $derived(saved ? detail.field_sources[field] : queued?.source ?? selection?.source ?? detail.field_sources[field]);
  const choice = $derived(options.find((option) => option.source === source) ?? options[0]);
  const explanation = $derived(choice?.reason.startsWith(`${detail.reason}. `)
    ? choice.reason.slice(detail.reason.length + 2)
    : choice?.reason);
  const conflict = $derived(Object.hasOwn(detail.fields_conflict, field) || !!choice?.original);
  const manual = $derived(!choice?.automatic || conflict || Object.hasOwn(detail.fields_different, field));
</script>

{#if choice}
  <div class="field-row" data-field={field}>
    <div>
      <code>{field}</code>
      {#if saved}<span class="label teal">Saved</span>
      {:else if rejected}<span class="label">Rejected</span>
      {:else if queued}<span class="label teal">Queued</span>
      {:else if conflict}<span class="label amber">Conflict</span>
      {:else if Object.hasOwn(detail.fields_different, field)}<span class="label amber">Different</span>
      {:else if manual}<span class="label amber">Review</span>
      {:else}<span class="label blue">Fill</span>{/if}
    </div>
    <div class="value">
      <span class="compact-label">Original BibTeX</span>{#if choice.original}{choice.original}{:else}<span class="missing">Missing</span>{/if}
    </div>
    <div class="candidate">
      <span class="compact-label">{saved ? "Saved value" : "Proposal"}</span>
      <div class="value">{saved ? detail.applied[field] : choice.value}</div>
      {#if options.length > 1 && !saved && !rejected && !queued}
        <select aria-label={`Source for ${field}`} value={choice.source} disabled={locked}
          onchange={(event) => {
            const next = options[event.currentTarget.selectedIndex];
            if (next) choose(next);
          }}>
          {#each options as option}
            <option value={option.source}>{option.source}</option>
          {/each}
        </select>
      {:else}
        <span class="provider-name">{choice.source || "Unknown source"}</span>
      {/if}
      {#if explanation && explanation !== detail.reason}<p class="reason">{explanation}</p>{/if}
    </div>
    <div class="actions">
      {#if queued}
        <button type="button" disabled={busy} onclick={() => undo(queued)}>Remove from queue</button>
      {:else if saved || rejected}
        <button type="button" disabled={locked} title={saved ? "Restore original value in file" : "Undo rejection"}
          onclick={() => edit({ restores: [{ entry_key: detail.entry_key, field }] }, `Restored ${detail.entry_key} · ${field}.`)}>
          {saved ? "Restore original" : "Undo rejection"}
        </button>
      {:else}
        <button type="button" disabled={locked} onclick={() => edit({ entry_key: detail.entry_key, rejected_fields: [field] }, `Rejected ${detail.entry_key} · ${field}.`)}>Reject</button>
        {#if manual}
          <button type="button" class="primary" disabled={locked || !choice.selectable || !choice.source}
            onclick={() => edit({ entry_key: detail.entry_key, accepted_fields: [field], selected_sources: { [field]: choice.source } }, `Saved ${detail.entry_key} · ${field}.`)}>
            Save
          </button>
        {:else}
          <button type="button" class="secondary" disabled={locked || !choice.selectable || !fill}
            onclick={() => fill && stage([fill])}>Queue</button>
        {/if}
      {/if}
    </div>
  </div>
{/if}
