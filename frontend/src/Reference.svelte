<script lang="ts">
  /** Evidence and field-level controls for the selected source detail. */
  import type { SvelteMap } from "svelte/reactivity";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import CircleMinus from "@lucide/svelte/icons/circle-minus";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import type { Command, Detail, Proposal } from "./api.ts";
  import { fieldId, type Fill } from "./review.ts";
  import ProposalRow from "./ProposalRow.svelte";

  let { detail, locked, here, queue, selected, stage, undo, edit, busy, deferred, defer }: {
    detail: Detail;
    locked: boolean;
    here: Fill[];
    queue: Fill[];
    selected: SvelteMap<string, Proposal>;
    stage: (items: Fill[]) => void;
    undo: (fill: Fill) => void;
    edit: (command: Command, message: string) => Promise<void>;
    busy: boolean;
    deferred: boolean;
    defer: (key: string) => void;
  } = $props();

  const queued = $derived(queue.filter((item) => item.entry_key === detail.entry_key));
  const proposals = $derived(Object.entries(detail.proposals));
  const pending = $derived(proposals.map(([field]) => field).filter((field) =>
    !Object.hasOwn(detail.applied, field) && !detail.rejected.includes(field) && !queued.some((q) => q.field === field),
  ));
  const extraMessages = $derived(detail.messages.filter((message) =>
    !detail.lint_messages.some((lint) => [lint.message, `[${lint.code}] ${lint.message}`].includes(message)),
  ));
  const evidence = $derived(Object.entries(detail.evidence));
  const identical = $derived(Object.entries(detail.fields_identical));
  const local = $derived(Object.entries(detail.fields_not_in_api));
  const confirmed = $derived(detail.status === "confirmed");
  const skipped = $derived(detail.status === "skipped" || detail.checking);
</script>

<article>
  <div class="meta">
    <code>{detail.entry_key}</code>
    {#if detail.line}<span>Original line {detail.line}</span>{/if}
    <button type="button" disabled={locked} aria-pressed={deferred} onclick={() => defer(detail.entry_key)}>
      {deferred ? "Deferred" : "Review later"}
    </button>
  </div>
  <h1>{detail.title || "Untitled reference"}</h1>
  <p class="byline">
    {detail.author || "Unknown author"}
    {#if detail.year}<span> · {detail.year}</span>{/if}
  </p>

  <section id="checks" aria-label="Validation results">
    <div class="finding">
      {#if confirmed}<CircleCheck class="teal" size={17}/>
      {:else if skipped}<CircleMinus size={17}/>
      {:else}<CircleAlert class="amber" size={17}/>{/if}
      <div>
        {#if !detail.checking}
          <strong class={{ teal: confirmed, amber: !skipped && !confirmed }}>
            {confirmed ? "Match confirmed" : detail.status === "skipped" ? "Lookup skipped" : detail.status}
          </strong>
        {/if}
        {detail.reason}
      </div>
    </div>
    {#each detail.lint_messages as lint}
      {const error = $derived(lint.level === "error")}
      <div class="finding">
        {#if error}<CircleAlert class="red" size={17}/>{:else}<TriangleAlert class="amber" size={17}/>{/if}
        <div>
          <strong class={{ red: error, amber: !error }}>{lint.level}</strong>
          {lint.message}
          <code>{lint.code}</code>
        </div>
      </div>
    {/each}
    {#each extraMessages as message}
      <div class="finding"><CircleAlert size={17}/><div>{message}</div></div>
    {/each}
    {#if evidence.length}
      <details id="evidence">
        <summary>Provider checks <span>{evidence.length}</span></summary>
        {#each evidence as [source, item]}
          <div class="provider">
            <strong>{source}</strong> <span class={{ red: item.status === "failed", teal: item.status === "found" }}>{item.status}</span>
            {item.reason}
            <dl>
              {#each Object.entries(detail.all_sources_data[source] ?? {}) as [name, value]}
                <dt>{name}</dt><dd>{value}</dd>
              {/each}
            </dl>
          </div>
        {/each}
      </details>
    {/if}
  </section>

  <section id="comparison" aria-labelledby="comparison-title">
    <div class="row section-title">
      <h2 id="comparison-title">Field comparison <span>{proposals.length + identical.length + local.length}</span></h2>
      {#if pending.length}
        <div class="actions">
          <button type="button" disabled={locked} onclick={() => edit({ entry_key: detail.entry_key, rejected_fields: pending }, `Rejected pending suggestions for ${detail.entry_key}.`)}>Reject remaining</button>
          <button type="button" id="stage-entry" disabled={locked || !here.length} onclick={() => stage(here)}>
            <ListPlus size={16}/> Queue fills <span class="number">{here.length} {here.length === 1 ? "field" : "fields"}</span>
          </button>
        </div>
      {/if}
    </div>
    {#if proposals.length}
      <p class="hint">Queue missing fields for later or save an individual choice. Review the BibTeX diff before writing.</p>
      <div class="comparison-grid">
        <div class="field-row columns" aria-hidden="true">
          <span>Field</span><span>Original BibTeX</span><span>Proposal &amp; source</span><span>Decision</span>
        </div>
        {#each proposals as [field, options]}
          {const id = $derived(fieldId(detail.entry_key, field))}
          <ProposalRow {field} {options} {detail} {locked} {busy} {edit} {stage} {undo}
            queued={queued.find((item) => item.field === field)}
            fill={here.find((item) => item.field === field)}
            selection={selected.get(id)} choose={(choice) => selected.set(id, choice)}/>
        {/each}
      </div>
    {/if}
    {#if identical.length || local.length}
      {#if proposals.length}
        <h3>Other fields <span>{identical.length + local.length}</span></h3>
      {/if}
      <div class="comparison-grid unchanged">
        <div class="field-row columns" aria-hidden="true"><span>Field</span><span>Original BibTeX</span><span>Comparison</span></div>
        {#each [...identical, ...local] as [field, value]}
          {const same = $derived(Object.hasOwn(detail.fields_identical, field))}
          <div class="field-row" data-field={field}>
            <code>{field}</code>
            <div class="value">{value}</div>
            <div class={["provenance", { teal: same }]}>
              {#if same}<CircleCheck size={14}/> Identical {detail.field_sources[field] ?? ""}
              {:else}Local only{/if}
            </div>
          </div>
        {/each}
      </div>
    {:else if !proposals.length}
      <p class="hint">This entry has no fields to compare.</p>
    {/if}
  </section>
</article>
