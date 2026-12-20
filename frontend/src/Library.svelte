<script lang="ts">
  /** Keep the source-ordered library keyboard traversable, with a bounded number of DOM rows. */
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import Search from "@lucide/svelte/icons/search";
  import type { Entry } from "./api.ts";
  import { badge, pageSize, pageStart } from "./review.ts";

  let { results, position, scrollRequest, select, query, queuedKeys, deferredKeys, move, search, clear, searchBox = $bindable() }: {
    results: Entry[];
    position: number;
    scrollRequest: { index: number };
    select: (position: number) => void;
    query: string;
    queuedKeys: Set<string>;
    deferredKeys: Set<string>;
    move: (position: number) => void;
    search: (query: string) => void;
    clear: () => void;
    searchBox: HTMLInputElement | undefined;
  } = $props();

  const start = $derived(pageStart(scrollRequest.index, results.length));
  const tabStop = $derived(position >= start && position < start + pageSize ? position : start);
  let list: HTMLElement;

  /** Keep a single focusable entry, leaving mobile focus to the detail pane when hidden. */
  export function focusSelection() {
    if (!list.clientHeight) return false;
    const current = list.querySelector<HTMLButtonElement>('[aria-current="true"]');
    current?.focus({ preventScroll: true });
    current?.scrollIntoView({ block: "nearest" });
    return !!current;
  }

  $effect(() => {
    // Keep a focused row synchronized when a filter removes a just-reviewed entry.
    position;
    if (list.contains(document.activeElement)) focusSelection();
  });

  $effect(() => {
    // Passive refreshes can change an entry's position. Only explicit requests move the list.
    scrollRequest;
    const reveal = () => list.querySelector('[aria-current="true"]')?.scrollIntoView({ block: "nearest" });
    if (list.clientHeight) return reveal();

    // Mobile navigation hides the list before layout. Follow that selection once on return.
    const observer = new ResizeObserver(() => {
      if (!list.clientHeight) return;
      observer.disconnect();
      // While hidden, earlier matches may have pushed the selected row across a page boundary.
      if (pageStart(position, results.length) !== start) select(position);
      else reveal();
    });
    observer.observe(list);
    return () => observer.disconnect();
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
          } else if (event.key === "Enter" && !event.isComposing) {
            event.preventDefault();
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
        tabindex={start + index === tabStop ? 0 : -1}
        onclick={() => move(start + index)}>
        <span class="row">
          <code title={entry.key}>{entry.key}</code>
          <span class={`marker ${state.tone}`}>{state.label}</span>
        </span>
        <span class="preview">{entry.title || "Untitled reference"}</span>
        {#if queuedKeys.has(entry.key)}
          <span class="queued">Queued</span>
        {/if}
        {#if deferredKeys.has(entry.key)}
          <span class="queued">Deferred</span>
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
