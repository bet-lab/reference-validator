<script lang="ts">
  /** Keep the source-ordered library keyboard traversable, with a bounded number of DOM rows. */
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Search from "@lucide/svelte/icons/search";
  import type { Entry } from "./api.ts";
  import { badge } from "./review.ts";

  let { results, position, query, queuedKeys, move, search, clear, searchBox = $bindable() }: {
    results: Entry[];
    position: number;
    query: string;
    queuedKeys: Set<string>;
    move: (position: number) => void;
    search: (query: string) => void;
    clear: () => void;
    searchBox: HTMLInputElement | undefined;
  } = $props();

  const pageSize = 80;
  const start = $derived(Math.floor(position / pageSize) * pageSize);
  let list: HTMLElement;
  $effect(() => {
    const index = position - start;
    if (results.length) list.children[index]?.scrollIntoView({ block: "nearest" });
  });
</script>

<aside id="library" aria-label="Reference library">
  <div class="tools">
    <div class="row"><h2>References</h2><span role="status">{results.length} {results.length === 1 ? "entry" : "entries"}</span></div>
    <label class="search">
      <Search size={16}/>
      <input id="search" type="search" placeholder="Search references" aria-label="Search references"
        bind:this={searchBox} value={query} oninput={(event) => search(event.currentTarget.value)}
        onkeydown={(event) => {
          if (event.key === "Escape") {
            event.preventDefault();
            search("");
            searchBox?.blur();
          } else if (event.key === "Enter") {
            searchBox?.blur();
            move(position);
          }
        }}/>
      {#if !query}<kbd>/</kbd>{/if}
    </label>
  </div>
  <div class="entries" bind:this={list}>
    {#each results.slice(start, start + pageSize) as entry, index}
      {const state = $derived(badge(entry))}
      <button type="button" data-entry={entry.key} class="library-entry" aria-current={start + index === position}
        onclick={() => move(start + index)}>
        <span class="row">
          <code title={entry.key}>{entry.key}</code>
          <span class={`marker ${state.tone}`}>{state.label}</span>
        </span>
        <span class="preview">{entry.title || "Untitled reference"}</span>
        {#if queuedKeys.has(entry.key)}
          <span class="queued">Queued</span>
        {/if}
      </button>
    {:else}
      <div class="empty">
        <p>No matching references</p>
        <button type="button" onclick={clear}>Clear search and filters</button>
      </div>
    {/each}
  </div>
  {#if results.length > pageSize}
    <div class="pager row">
      <button type="button" class="icon" aria-label="Previous page" disabled={!start} onclick={() => move(start - pageSize)}><ChevronLeft size={17}/></button>
      <span>{start + 1}–{Math.min(start + pageSize, results.length)} of {results.length}</span>
      <button type="button" class="icon" aria-label="Next page" disabled={start + pageSize >= results.length} onclick={() => move(start + pageSize)}><ChevronRight size={17}/></button>
    </div>
  {/if}
</aside>
