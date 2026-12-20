<script lang="ts">
  /** The mounted workspace owns the snapshot, unsaved choices, requests and keyboard focus. */
  import { onMount, tick } from "svelte";
  import { SvelteMap } from "svelte/reactivity";
  import BookOpenCheck from "@lucide/svelte/icons/book-open-check";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import FileText from "@lucide/svelte/icons/file-text";
  import Keyboard from "@lucide/svelte/icons/keyboard";
  import List from "@lucide/svelte/icons/list";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import Save from "@lucide/svelte/icons/save";
  import X from "@lucide/svelte/icons/x";
  import { readEntry, readProgress, readReview, submit, type Command, type Detail, type Proposal, type Review } from "./api.ts";
  import { availableFills, detailRequest, fieldId, filters, mergeRows, nextAttention, search, type Fill, type Filter } from "./review.ts";
  import Library from "./Library.svelte";
  import Reference from "./Reference.svelte";

  let review = $state.raw<Review>();
  let detail = $state.raw<Detail>();
  let query = $state("");
  let filter = $state<Filter>("All");
  let activeKey = $state<string>();
  // The source line also distinguishes read-only rows with duplicate citekeys.
  let activeLine = $state<number | null>();
  let scrollRequest = $state.raw({ index: 0 });
  let showingDetail = $state(false);
  let queue = $state.raw<Fill[]>([]);
  const selected = new SvelteMap<string, Proposal>();
  let busy = $state(false);
  let stale = $state(false);
  let loadError = $state("");
  let entryError = $state("");
  let editError = $state("");
  let notice = $state("");
  let reloadEntry = $state(0);

  let searchBox = $state<HTMLInputElement>();
  let panel = $state<HTMLElement>();
  let shortcuts: HTMLDialogElement;
  const page = new AbortController();
  const names: Filter[] = ["All", "Needs attention", "Errors", "Conflicts", "Fills", "Verified", "Queued"];
  const queuedFields = $derived(new Set(queue.map((fill) => fieldId(fill.entry_key, fill.field))));
  const queuedKeys = $derived(new Set(queue.map((fill) => fill.entry_key)));
  const all = $derived(review?.entries ?? []);
  const matches = $derived(search(all, query));
  const results = $derived(matches.filter((e) => filters[filter](e, queuedKeys)));
  const position = $derived(Math.max(0, results.findIndex((e) => e.key === activeKey && e.line === activeLine)));
  const current = $derived(results[position]);
  const currentKey = $derived(current?.key);
  const currentChecking = $derived(current?.checking);
  const finalRevision = $derived(review?.progress.running ? undefined : review?.revision);
  const nextReview = $derived(nextAttention(results, position));
  const locked = $derived(!review || review.progress.running || !!review.issues.length || busy || stale);
  const fills = $derived(availableFills(all, selected, queuedFields));
  const here = $derived(fills.filter((fill) => fill.entry_key === current?.key));

  /** Poll counters serially. Only refresh the list while writes are still disabled. */
  async function load() {
    loadError = "";
    const { signal } = page;
    try {
      if (review?.progress.running) {
        const progress = await readProgress(signal);
        if (progress.running && progress.completed === review.progress.completed) return;
      }
      review = await readReview(signal);
    } catch (error) {
      if (!signal.aborted) loadError = String(error);
    }
  }

  onMount(() => {
    let timer: number;
    /** Stop polling on completion, error or unmount. Errors require a deliberate retry. */
    async function refresh() {
      await load();
      if (!page.signal.aborted && !loadError && review?.progress.running) {
        timer = window.setTimeout(refresh, 750);
      }
    }
    retry = refresh;
    void refresh();
    return () => {
      clearTimeout(timer);
      page.abort();
    };
  });
  let retry = $state<() => Promise<void>>();

  $effect(() => {
    // Fetch again when this entry finishes checking, not on unrelated preview updates.
    currentChecking;
    reloadEntry;
    const request = detailRequest(currentKey, finalRevision, busy);
    entryError = "";
    if (!request) return;
    const controller = new AbortController();
    readEntry(request.key, controller.signal).then((entry) => {
      if (controller.signal.aborted || busy) return;
      if (request.accepts(entry.revision)) detail = entry;
      else stale = true;
    }).catch((error) => {
      if (!controller.signal.aborted) entryError = String(error);
    });
    return () => controller.abort();
  });

  $effect(() => {
    currentKey;
    if (panel) panel.scrollTop = 0;
  });

  /** Preserve an in-memory draft if the connection or revision check fails. */
  async function edit(command: Command, message: string) {
    if (locked || !review) return;
    busy = true;
    notice = "";
    editError = "";
    try {
      const result = await submit(command, review.revision, page.signal);
      const index = position;
      const key = currentKey;
      review = { ...review, entries: mergeRows(all, result.changed), revision: result.revision };
      if ("changes" in command) queue = [];
      if (key !== currentKey) select(Math.min(index, results.length - 1));
      notice = message;
    } catch (error) {
      editError = String(error);
    } finally {
      busy = false;
    }
  }

  /** Reveal an explicit selection, even when a new search retains the same first result. */
  function select(index: number) {
    activeKey = results[index]?.key;
    activeLine = results[index]?.line;
    scrollRequest = { index };
  }

  /** Clicking or navigating explicitly opens detail on narrow screens. */
  function move(index: number) {
    if (!results[index]) return;
    select(index);
    showingDetail = true;
  }

  /** Move to the first search result and return to the list on narrow screens. */
  function reset(value: string, category: Filter) {
    query = value;
    filter = category;
    showingDetail = false;
    select(0);
  }

  /** Only stage pending automatic fields. Do not submit, even for a single fill. */
  function stage(items: Fill[]) {
    if (locked || !items.length) return;
    notice = "";
    queue = [...queue, ...items];
  }

  /** Discard just one browser-local choice without touching the file. */
  function undo(fill: Fill) {
    if (busy) return;
    const index = position;
    const key = currentKey;
    queue = queue.filter((item) => item.entry_key !== fill.entry_key || item.field !== fill.field);
    if (key !== currentKey) select(Math.min(index, results.length - 1));
  }

  /** Stop accidental navigation when changes have not been acknowledged by the server. */
  function guard(event: BeforeUnloadEvent) {
    if (queue.length || busy) {
      event.preventDefault();
      event.returnValue = true;
    }
  }

  /** Ignore text controls, modified shortcuts, held action keys and the modal. No shortcut writes. */
  async function keyboard(event: KeyboardEvent) {
    if (shortcuts.open || event.altKey || event.ctrlKey || event.metaKey || event.isComposing ||
        event.defaultPrevented || (event.shiftKey && event.key !== "?")) return;
    if (event.target instanceof HTMLElement &&
        (event.target.isContentEditable || event.target.closest("input, select, textarea, [contenteditable]"))) return;
    const key = event.key;
    const positions = new Map([
      ["ArrowLeft", position - 1], ["ArrowUp", position - 1], ["k", position - 1],
      ["ArrowRight", position + 1], ["ArrowDown", position + 1], ["j", position + 1],
      ["PageUp", position - 10], ["PageDown", position + 10], ["Home", 0], ["End", results.length - 1],
    ]);
    const index = positions.get(key);
    if (index !== undefined) {
      event.preventDefault();
      move(Math.max(0, Math.min(index, results.length - 1)));
    } else if (!event.repeat && key === "/") {
      event.preventDefault();
      showingDetail = false;
      await tick();
      searchBox?.focus();
      searchBox?.select();
    } else if (!event.repeat && key === "?") shortcuts.showModal();
    else if (key === "Escape") showingDetail = false;
    else if (key === "n") move(nextReview);
    else if (!event.repeat && key === "a" && detail?.entry_key === currentKey && detail?.revision === review?.revision && here[0] && panel?.clientWidth) stage([here[0]]);
    else if (!event.repeat && key === "u") {
      const last = queue.at(-1);
      if (last) undo(last);
    }
  }
</script>

<svelte:window onkeydown={keyboard} onbeforeunload={guard} />

<div id="workspace" class={{ reading: showingDetail && !!current }}>
  <header id="topbar">
    <div class="identity">
      <span class="logo"><BookOpenCheck size={21} /></span>
      <strong>BibTeX Validator</strong>
      {#if review}
        <span class="filename" title={review.file}>
          <FileText size={15} /><span>{review.file.split(/[\\/]/).pop()}</span>
        </span>
      {/if}
    </div>
    {#if review}
      {const { progress } = $derived(review)}
      <div class="validation" role="status">
        {#if progress.running}
          <progress value={progress.completed} max={progress.total || 1}></progress>
          Checking {progress.completed} of {progress.total}
        {:else}
          <CircleCheck size={15} />
          {progress.completed} of {progress.total} checked
        {/if}
        <span class="mode">{review.offline ? "Offline" : "Online"}</span>
      </div>
    {/if}
    <button type="button" class="icon shortcuts" onclick={() => shortcuts.showModal()} title="Keyboard shortcuts (?)" aria-label="Keyboard shortcuts">
      <Keyboard size={19}/>
    </button>
    <button type="button" id="stage-all" disabled={locked || !fills.length} title="Queue confirmed missing fields across the entire bibliography" onclick={() => stage(fills)}>
      <ListPlus size={16} /> Queue all fills <span class="number">{fills.length}</span>
    </button>
    <button type="button" id="save-batch" class="primary" disabled={locked || !queue.length}
      onclick={() => edit({ changes: queue }, `Saved ${queue.length} queued ${queue.length === 1 ? "fill" : "fills"}.`)}>
      <Save size={15} /> {busy ? "Updating…" : "Save queued"} <span class="number">{queue.length}</span>
    </button>
  </header>
  {#if loadError}
    <div class="alert" role="alert">{loadError} <button type="button" onclick={retry}>Retry</button></div>
  {/if}
  {#if stale}
    <div class="alert" role="alert">This review has changed. Reload to start a new review and discard unsaved choices.
      <button type="button" onclick={() => window.location.reload()}>Reload</button>
    </div>
  {/if}
  {#if editError && !stale}
    <div class="alert" role="alert">
      <span>Update not confirmed. {editError}</span>
      <button type="button" class="icon" aria-label="Dismiss error" onclick={() => editError = ""}><X size={16}/></button>
    </div>
  {/if}
  {#if notice}
    <div class="notice" role="status">{notice}
      <button type="button" class="icon" aria-label="Dismiss confirmation" onclick={() => notice = ""}><X size={16}/></button>
    </div>
  {/if}
  {#if review}
    {#if review.issues.length}
      <div class="alert" role="alert"><strong>Read only</strong> {review.issues.join(" ")}</div>
    {:else if review.progress.running}
      <div class="notice">You can review entries now. Editing unlocks when validation finishes.</div>
    {/if}
    <nav id="filters" aria-label="Filter references">
      {#each names as name}
        <button type="button" data-filter={name} aria-pressed={filter === name} onclick={() => reset(query, name)}>
          {name}<span class="number">{matches.filter((e) => filters[name](e, queuedKeys)).length}</span>
        </button>
      {/each}
      {#if queue.length}
        <button type="button" class="clear" disabled={busy} onclick={() => queue = []}>Clear queue</button>
      {/if}
    </nav>
    <div class="panes">
      <Library {results} {position} {scrollRequest} {select} {query} {queuedKeys} {move} bind:searchBox
        search={(value) => reset(value, filter)} clear={() => reset("", "All")} />
      <main aria-label="Selected reference">
        {#if current}
          <div class="navigate">
            <button type="button" class="back" onclick={() => showingDetail = false}><List size={16}/> List</button>
            <button type="button" class="icon" aria-label="Previous entry" title="Previous entry (K)" disabled={!position} onclick={() => move(position - 1)}><ChevronLeft size={17}/></button>
            <span class="position">{position + 1} of {results.length}</span>
            <button type="button" class="icon" aria-label="Next entry" title="Next entry (J)" disabled={position >= results.length - 1} onclick={() => move(position + 1)}><ChevronRight size={17}/></button>
            <button type="button" class="next-review" disabled={nextReview === -1} onclick={() => move(nextReview)}>Next to review <kbd>N</kbd></button>
          </div>
          <section id="detail" aria-label={current.key} bind:this={panel}>
            {#if entryError}
              <div class="alert" role="alert">{entryError} <button type="button" onclick={() => reloadEntry++}>Retry</button></div>
            {:else if detail && detail.entry_key === current.key}
              <Reference {detail} locked={locked || detail.revision !== review.revision} {here} {queue} {selected} {stage} {undo} {edit} {busy} />
            {:else}
              <p role="status">{stale ? "This entry is out of date." : "Loading entry…"}</p>
            {/if}
          </section>
        {:else}
          <p class="empty">{all.length ? "No references match these filters." : "No references found."}</p>
        {/if}
      </main>
    </div>
  {:else if !loadError}
    <p class="empty" role="status">Loading bibliography…</p>
  {/if}
</div>
<dialog bind:this={shortcuts} aria-labelledby="help-title">
  <div class="row">
    <h2 id="help-title">Keyboard shortcuts</h2>
    <button type="button" class="icon" aria-label="Close shortcuts" onclick={() => shortcuts.close()}><X size={18}/></button>
  </div>
  <dl>
    <dt>Search references</dt><dd><kbd>/</kbd></dd>
    <dt>Previous / next entry</dt><dd><kbd>K</kbd> <kbd>J</kbd> or arrow keys</dd>
    <dt>First / last entry</dt><dd><kbd>Home</kbd> <kbd>End</kbd></dd>
    <dt>Move ten entries</dt><dd><kbd>Page Up</kbd> <kbd>Page Down</kbd></dd>
    <dt>Next to review</dt><dd><kbd>N</kbd></dd>
    <dt>Queue next eligible fill</dt><dd><kbd>A</kbd></dd>
    <dt>Undo last queued fill</dt><dd><kbd>U</kbd></dd>
    <dt>Close / return to list</dt><dd><kbd>Esc</kbd></dd>
    <dt>Show shortcuts</dt><dd><kbd>?</kbd></dd>
  </dl>
  <p>Shortcuts pause while typing or selecting a source. Queued changes stay in this tab until you save.</p>
</dialog>
