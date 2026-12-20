<script lang="ts">
  /** The mounted workspace owns the snapshot, unsaved choices, requests and keyboard focus. */
  import { onMount, tick } from "svelte";
  import { SvelteMap } from "svelte/reactivity";
  import BookOpenCheck from "@lucide/svelte/icons/book-open-check";
  import ChevronLeft from "@lucide/svelte/icons/chevron-left";
  import ChevronRight from "@lucide/svelte/icons/chevron-right";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import FileText from "@lucide/svelte/icons/file-text";
  import Keyboard from "@lucide/svelte/icons/keyboard";
  import List from "@lucide/svelte/icons/list";
  import X from "@lucide/svelte/icons/x";
  import { preview, readEntry, readProgress, readReview, resumeRejected, retryFailed, submit,
    type Command, type Detail, type Entry, type Proposal, type Restore, type Review } from "./api.ts";
  import { availableFills, detailRequest, fieldCount, fieldId, filters, mergeRows, needsPreview,
    nextAttention, search, undoFor, type Fill, type Filter } from "./review.ts";
  import { DraftConflict, DraftSession, type Draft, type DraftUnavailable } from "./drafts.ts";
  import Duplicate from "./Duplicate.svelte";
  import Library from "./Library.svelte";
  import Preview from "./Preview.svelte";
  import Queue from "./Queue.svelte";
  import Reference from "./Reference.svelte";
  import Submission from "./Submission.svelte";

  let review = $state.raw<Review>();
  let detail = $state.raw<Detail>();
  let query = $state("");
  let filter = $state<Filter>("All");
  // The server preserves source order, even for duplicate keys on the same line.
  let activeIndex = $state(0);
  let scrollRequest = $state.raw({ index: 0 });
  let showingDetail = $state(false);
  let showingChecks = $state(false);
  let queue = $state.raw<Fill[]>([]);
  let deferred = $state.raw<string[]>([]);
  let draft = $state.raw<Draft | null>(null);
  let drafts: DraftSession;
  let draftError = $state.raw<DraftConflict | DraftUnavailable>();
  let writingDraft = $state(false);
  const conflict = $derived(draftError instanceof DraftConflict);
  const selected = new SvelteMap<string, Proposal>();
  let busy = $state(false);
  let stale = $state(false);
  let loadError = $state("");
  let entryError = $state("");
  let editError = $state("");
  let notice = $state.raw<{ message: string; undo?: Restore; label?: string }>();
  let pending = $state.raw<{ command: Command; message: string; revision: string; diff: string; opener: Element | null }>();
  let reloadEntry = $state(0);

  let searchBox = $state<HTMLInputElement>();
  let panel = $state<HTMLElement>();
  let library = $state<Library>();
  let shortcuts: HTMLDialogElement;
  let files = $state<HTMLDialogElement>();
  const page = new AbortController();
  const names: Filter[] = ["All", "Needs attention", "Errors", "Conflicts", "Fills", "Verified", "Queued", "Deferred"];
  const queuedFields = $derived(new Set(queue.map((fill) => fieldId(fill.entry_key, fill.field))));
  const queuedKeys = $derived(new Set(queue.map((fill) => fill.entry_key)));
  const deferredKeys = $derived(new Set(deferred));
  const all = $derived(review?.entries ?? []);
  const failed = $derived(all.filter((entry) => entry.failed).length);
  const matches = $derived(search(all, query));
  const results = $derived(matches.filter((e) => filters[filter](e, queuedKeys, deferredKeys)));
  const position = $derived(Math.max(0, results.findIndex((entry) => entry === all[activeIndex])));
  const current = $derived(results[position]);
  const currentKey = $derived(current?.key);
  const currentDuplicate = $derived(current?.duplicate);
  const currentChecking = $derived(current?.checking);
  const finalRevision = $derived(review?.progress.running ? undefined : review?.revision);
  const nextReview = $derived(nextAttention(results, position));
  const locked = $derived(!review || review.progress.running || !!review.issues.length || !!failed || busy || writingDraft || stale || conflict || !!draft || !!pending);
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
      await openReview(() => readReview(signal));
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
    const request = detailRequest(currentKey, finalRevision, busy, currentDuplicate);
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
    activeIndex;
    if (panel) panel.scrollTop = 0;
  });

  /** Keep the failed run read-only until the server supplies the complete replacement review. */
  async function retryChecks() {
    if (!review?.retryable || !failed || busy || stale) return;
    busy = true;
    editError = "";
    try {
      const { revision } = review;
      await openReview(() => retryFailed(revision, page.signal));
      if (!failed) notice = { message: "Failed checks completed." };
    } catch (error) {
      editError = String(error);
    } finally {
      busy = false;
    }
  }

  /** Align draft history with the start of the read, including responses delayed past a save. */
  async function openReview(read: () => Promise<Review>) {
    const loaded = await DraftSession.load(read);
    review = loaded.review;
    if (review.progress.running) return;
    drafts = loaded.session;
    draft = drafts.draft;
    draftError = drafts.changed() ? new DraftConflict() : undefined;
  }

  /** Check before an edit and again in the storage lock when publishing the result. */
  function draftChanged() {
    if (drafts.changed()) draftError = new DraftConflict();
    return conflict;
  }

  /** Wait for any other tab's save before displaying a local change as accepted. */
  async function remember(nextQueue: Fill[], nextDeferred: string[]) {
    if (!review || draft || writingDraft) return;
    writingDraft = true;
    try {
      draftError = await drafts.update(review, { queue: nextQueue, deferred: nextDeferred });
      if (conflict) return;
      const index = position;
      const key = currentKey;
      queue = nextQueue;
      deferred = nextDeferred;
      if (key !== currentKey) select(Math.min(index, results.length - 1));
    } finally {
      writingDraft = false;
    }
  }

  /** Forget the browser copy without changing the working queue, session choices or bibliography. */
  async function forget() {
    if (!review || busy || writingDraft || review.progress.running || conflict) return;
    writingDraft = true;
    try {
      draftError = await drafts.update(review);
      if (!draftError) draft = null;
      files?.close();
    } finally {
      writingDraft = false;
    }
  }

  /** Keep the final stale check, request and draft publication together under one browser lock. */
  async function mutate(before: Review, request: () => ReturnType<typeof submit>, nextQueue: Fill[], nextDeferred: string[]) {
    const result = await drafts.commit(async () => {
      const { changed, revision, storage_key } = await request();
      return { ...before, entries: mergeRows(before.entries, changed), revision, storage_key };
    }, { queue: nextQueue, deferred: nextDeferred });
    if (result instanceof DraftConflict) {
      draftError = result;
      return false;
    }
    const index = position;
    const key = currentKey;
    review = result.review;
    draftError = result.error;
    queue = nextQueue;
    deferred = nextDeferred;
    if (key !== currentKey) select(Math.min(index, results.length - 1));
    return true;
  }

  /** Restore local progress only after any session-only rejections have been acknowledged. */
  async function resume() {
    if (!review || !draft || busy || writingDraft || stale || draftChanged()) return;
    busy = true;
    editError = "";
    try {
      const { revision } = review;
      const { rejected, queue: resumedQueue, deferred: resumedDeferred } = draft;
      if (rejected.length) {
        const accepted = await mutate(review, () => resumeRejected(rejected, revision, page.signal), resumedQueue, resumedDeferred);
        if (!accepted) return;
      } else {
        draftError = await drafts.update(review, draft);
        if (conflict) return;
        queue = resumedQueue;
        deferred = resumedDeferred;
      }
      draft = null;
      if (!draftError) notice = { message: "Draft resumed. No file was written." };
    } catch (error) {
      editError = String(error);
    } finally {
      busy = false;
    }
  }

  /** File writes wait for approval of a revision-bound diff. Session-only decisions bypass it. */
  async function edit(command: Command, message: string) {
    if (locked || !review || draftChanged()) return;
    const { revision } = review;
    if (!needsPreview(command, all)) return commit(command, message, revision);
    const opener = document.activeElement;
    busy = true;
    editError = "";
    try {
      const diff = await preview(command, revision, page.signal);
      pending = { command, message, revision, diff, opener };
    } catch (error) {
      editError = String(error);
    } finally {
      busy = false;
    }
  }

  /** Restore keyboard position after the opener has been re-enabled and the modal removed. */
  async function cancelPreview() {
    const opener = pending?.opener;
    pending = undefined;
    await tick();
    if (opener instanceof HTMLElement && opener.isConnected && !opener.matches(":disabled")) opener.focus();
    else library?.focusSelection();
  }

  /** Consume the displayed proposal once, including the exact revision shown in the dialog. */
  function confirmWrite() {
    if (!pending) return;
    const { command, message, revision } = pending;
    pending = undefined;
    return commit(command, message, revision);
  }

  /** A failed write leaves the queue, draft and prior undo targets untouched. */
  async function commit(command: Command, message: string, revision: string) {
    if (locked || !review || review.revision !== revision || draftChanged()) return;
    busy = true;
    editError = "";
    try {
      const accepted = await mutate(review, () => submit(command, revision, page.signal), "changes" in command ? [] : queue, deferred);
      if (!accepted) return;
      notice = "restores" in command ? { message } : {
        message,
        undo: undoFor(command),
        label: "rejected_fields" in command ? "Undo rejection" : "Undo save",
      };
    } catch (error) {
      editError = String(error);
    } finally {
      busy = false;
    }
  }

  /** Reveal an explicit selection, even when a new search retains the same first result. */
  function select(index: number) {
    const entry = results[index];
    activeIndex = entry ? all.indexOf(entry) : 0;
    scrollRequest = { index };
  }

  /** Move focus with explicit navigation, using the detail pane when the list is hidden. */
  async function move(index: number) {
    if (!results[index]) return;
    select(index);
    showingDetail = true;
    await tick();
    if (!library?.focusSelection()) {
      // Short screens scroll the whole page. A deep list selection should still show the heading.
      window.scrollTo(0, 0);
      panel?.focus({ preventScroll: true });
    }
  }

  /** Recover the exact library row after closing the narrow-screen detail. */
  async function back() {
    showingDetail = false;
    await tick();
    library?.focusSelection();
  }

  /** A submission finding identifies a specific source row even outside the active filters. */
  function openFinding(entry: Entry) {
    showingChecks = false;
    reset("", "All");
    return move(all.indexOf(entry));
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
    if (locked || !items.length || draftChanged()) return;
    return remember([...queue, ...items], deferred);
  }

  /** Discard one or all browser-local choices without touching the file. */
  function undo(fill?: Fill) {
    if (busy || writingDraft || pending || draftChanged()) return;
    const items = fill ? queue.filter((item) => item.entry_key !== fill.entry_key || item.field !== fill.field) : [];
    return remember(items, deferred);
  }

  /** Mark a unique reference for later without accepting or dismissing its proposals. */
  function defer(key: string) {
    if (locked || currentDuplicate || draftChanged()) return;
    const entries = deferredKeys.has(key) ? deferred.filter((item) => item !== key) : [...deferred, key];
    return remember(queue, entries);
  }

  /** Warn when leaving could lose progress or interrupt an unacknowledged request. */
  function guard(event: BeforeUnloadEvent) {
    if (writingDraft || (draftError && !conflict) || busy) {
      event.preventDefault();
      event.returnValue = true;
    }
  }

  /** Ignore text controls, modified shortcuts, held action keys and the modal. No shortcut writes. */
  async function keyboard(event: KeyboardEvent) {
    if (document.querySelector("dialog[open]") || event.altKey || event.ctrlKey || event.metaKey || event.isComposing ||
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
      await move(Math.max(0, Math.min(index, results.length - 1)));
    } else if (!event.repeat && key === "/") {
      event.preventDefault();
      showingDetail = false;
      await tick();
      searchBox?.focus();
      searchBox?.select();
    } else if (!event.repeat && key === "?") shortcuts.showModal();
    else if (key === "Escape") await back();
    else if (key === "n") await move(nextReview);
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
        <button type="button" class="filename" title={review.destination} onclick={() => files?.showModal()}
          aria-label={`File and draft settings, ${review.in_place ? "original" : "separate output"} · ${review.destination}`}>
          <FileText size={15} /><span>{review.in_place ? "Original" : "Separate output"} · {review.destination.split(/[\\/]/).pop()}</span>
        </button>
      {/if}
    </div>
    {#if review}
      {const { progress } = $derived(review)}
      <div class="validation" role="status">
        {#if progress.running}
          <progress value={progress.completed} max={progress.total || 1}></progress>
          Checking {progress.completed} of {progress.total}
        {:else if failed || review.issues.length}
          <CircleAlert size={15} class="red" />
          {failed ? `${failed} failed` : "Read only"}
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
    <button type="button" id="submission" class="secondary" disabled={!review} aria-label="Submission checks"
      onclick={() => showingChecks = true}>
      <span>Submission</span> checks
    </button>
  </header>
  {#if loadError}
    <div class="alert" role="alert">{loadError} <button type="button" onclick={retry}>Retry</button></div>
  {/if}
  {#if stale && !conflict}
    <div class="alert" role="alert">This review has changed. Reload to get the current version.
      <button type="button" onclick={() => window.location.reload()}>Reload</button>
    </div>
  {/if}
  {#if editError && !stale}
    <div class="alert" role="alert">
      <span>Update not confirmed. {editError}</span>
      <button type="button" class="icon" aria-label="Dismiss error" onclick={() => editError = ""}><X size={16}/></button>
    </div>
  {/if}
  {#if draftError}
    <div class="alert" role="alert">
      <span>{draftError.message}</span>
      {#if conflict}
        <button type="button" disabled={busy || writingDraft} onclick={() => window.location.reload()}>Reload</button>
      {/if}
    </div>
  {/if}
  {#if notice}
    {const undoCommand = $derived(notice.undo)}
    <div class="notice" role="status">
      <span>{notice.message}</span>
      {#if undoCommand}
        <button type="button" disabled={locked} onclick={() => edit(undoCommand, `Restored ${fieldCount(undoCommand.restores)}.`)}>{notice.label}</button>
      {/if}
      <button type="button" class="icon" aria-label="Dismiss confirmation" onclick={() => notice = undefined}><X size={16}/></button>
    </div>
  {/if}
  {#if review}
    {#if draft && !conflict}
      <div class="notice" role="status">
        <span><strong>Resume browser draft?</strong> {draft.queue.length} queued {draft.queue.length === 1 ? "field" : "fields"} · {draft.rejected.length} rejected · {draft.deferred.length} deferred</span>
        <button type="button" class="primary" disabled={busy || stale || writingDraft} onclick={resume}>Resume</button>
        <button type="button" disabled={busy || writingDraft} onclick={forget}>Discard</button>
      </div>
    {/if}
    {#if review.issues.length || failed}
      <div class="alert" role="alert">
        <span><strong>Read only</strong> {review.issues.join(" ")}</span>
        {#if failed}
          <div class="actions">
            <button type="button" onclick={() => reset("", "Errors")}>View errors</button>
            <button type="button" disabled={busy || stale || !review.retryable}
              onclick={retryChecks}>{busy ? "Retrying…" : `Retry failed (${failed})`}</button>
          </div>
        {/if}
      </div>
    {:else if review.progress.running}
      <div class="notice">You can review entries now. Editing unlocks when validation finishes.</div>
    {/if}
    {#if fills.length || queue.length}
      <Queue {results} {fills} {queue} {stage} {locked} busy={busy || writingDraft || conflict} show={() => reset("", "Queued")}
        clear={() => undo()} save={() => edit({ changes: queue }, `Saved ${fieldCount(queue)}.`)} />
    {/if}
    <nav id="filters" aria-label="Filter references">
      {#each names as name}
        {const count = $derived(matches.filter((e) => filters[name](e, queuedKeys, deferredKeys)).length)}
        <button type="button" data-filter={name} aria-pressed={filter === name}
          title={`${count} ${count === 1 ? "reference" : "references"} matching this search`} onclick={() => reset(query, name)}>
          {name}<span class="number">{count}</span>
        </button>
      {/each}
    </nav>
    <div class="panes">
      <Library {results} {position} {scrollRequest} {select} {query} {queuedKeys} {deferredKeys} {move} bind:searchBox bind:this={library}
        search={(value) => reset(value, filter)} clear={() => reset("", "All")} />
      <main aria-label="Selected reference">
        {#if current}
          <div class="navigate">
            <button type="button" class="back" onclick={back}><List size={16}/> List</button>
            <button type="button" class="icon" aria-label="Previous entry" title="Previous entry (K)" disabled={!position} onclick={() => move(position - 1)}><ChevronLeft size={17}/></button>
            <span class="position">{position + 1} of {results.length}</span>
            <button type="button" class="icon" aria-label="Next entry" title="Next entry (J)" disabled={position >= results.length - 1} onclick={() => move(position + 1)}><ChevronRight size={17}/></button>
            <button type="button" class="next-review" disabled={nextReview === -1} onclick={() => move(nextReview)}>Next to review <kbd>N</kbd></button>
          </div>
          <section id="detail" aria-label={current.key} bind:this={panel} tabindex="-1">
            {#if current.duplicate}
              <Duplicate entries={all.filter((entry) => entry.key === current.key)} />
            {:else if entryError}
              <div class="alert" role="alert">{entryError} <button type="button" onclick={() => reloadEntry++}>Retry</button></div>
            {:else if detail && detail.entry_key === current.key}
              <Reference {detail} locked={locked || detail.revision !== review.revision} {here} {queue} {selected}
                {stage} {undo} {edit} busy={busy || writingDraft || conflict} {defer} deferred={deferredKeys.has(current.key)} />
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
{#if review}
  {#if showingChecks}
    <Submission {review} onselect={openFinding} onclose={() => showingChecks = false} />
  {/if}
  {#if pending}
    <Preview {review} {results} command={pending.command} diff={pending.diff}
      onconfirm={confirmWrite} onclose={cancelPreview} />
  {/if}
  <dialog bind:this={files} id="files" aria-labelledby="files-title">
    <div class="row">
      <h2 id="files-title">File and draft settings</h2>
      <button type="button" class="icon" aria-label="Close file settings" onclick={() => files?.close()}><X size={18}/></button>
    </div>
    <div class="destination">
      {#if !review.in_place}<p>Input · {review.file}</p>{/if}
      <strong>{review.in_place ? "Writes to the original file" : "Writes to a separate file"}</strong>
      <code>{review.destination}</code>
    </div>
    <p>Queued fields, rejections and deferred references are saved in this browser. Clearing the draft leaves your current review and files unchanged.</p>
    <button type="button" disabled={busy || review.progress.running || conflict || writingDraft} onclick={forget}>Clear saved draft</button>
  </dialog>
{/if}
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
  <p>Shortcuts pause while typing or selecting a source. Queueing and removing a fill leave the file unchanged.</p>
</dialog>
