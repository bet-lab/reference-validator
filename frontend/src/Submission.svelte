<script lang="ts">
  /** Modal submission check over the current snapshot. Selecting a finding opens its entry. */
  import { onMount } from "svelte";
  import ChevronDown from "@lucide/svelte/icons/chevron-down";
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import CircleCheck from "@lucide/svelte/icons/circle-check";
  import CircleDashed from "@lucide/svelte/icons/circle-dashed";
  import CircleMinus from "@lucide/svelte/icons/circle-minus";
  import TriangleAlert from "@lucide/svelte/icons/triangle-alert";
  import X from "@lucide/svelte/icons/x";
  import type { Entry, Review } from "./api.ts";
  import { groupTitles, plural, preflight, severities, type Check, type Severity } from "./preflight.ts";

  let { review, onselect, onclose }: {
    review: Review;
    onselect: (entry: Entry) => void;
    onclose: () => void;
  } = $props();

  const report = $derived(preflight(review));
  const groups = $derived(severities.map((severity) =>
    [severity, report.checks.filter((check) => check.severity === severity)] as const));
  const selectable = $derived(report.checks.some((check) => check.items.some((item) => item.entry)));
  const icons = { block: CircleAlert, review: TriangleAlert, unchecked: CircleMinus, pass: CircleCheck, running: CircleDashed };
  const tones: Record<Severity | "running", string> = { block: "red", review: "amber", unchecked: "", pass: "teal", running: "" };
  const step = 25;

  // Toggled sections and longer lists survive progress refreshes because checks are keyed by id.
  let opened = $state<Record<string, boolean>>({});
  let shown = $state<Record<string, number>>({});
  let dialog: HTMLDialogElement;
  let verdict: HTMLElement;
  const headings: Partial<Record<Severity, HTMLElement>> = {};
  let opener: Element | null = null;
  let chosen = false;

  onMount(() => {
    opener = document.activeElement;
    dialog.showModal();
    verdict.focus();
  });

  /** Expand what blocks submission. Review items open only when nothing blocks. */
  function isOpen(check: Check) {
    return opened[check.id] ?? (check.severity === "block" || (check.severity === "review" && !report.counts.block));
  }

  /** Restore focus to the control that opened the dialog unless an entry took it. */
  function closed() {
    if (!chosen && opener instanceof HTMLElement && opener.isConnected) opener.focus();
    onclose();
  }

  function choose(entry: Entry) {
    chosen = true;
    onselect(entry);
    dialog.close();
  }

  function jump(severity: Severity) {
    const heading = headings[severity];
    heading?.scrollIntoView({ block: "start" });
    heading?.focus({ preventScroll: true });
  }
</script>

<!-- Escape closes natively. A backdrop click is a pointer shortcut for the close button. -->
<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions -->
<dialog bind:this={dialog} class="submission" aria-labelledby="submission-title" aria-describedby="submission-verdict"
  onclose={closed}
  onclick={(event) => { if (event.target === dialog) dialog.close(); }}
  onkeydown={(event) => event.stopPropagation()}>
  <div class="frame">
    <header>
      <div class="heading">
        <h2 id="submission-title">Submission check</h2>
        <span class="file" title={review.file}>{review.file.split(/[\\/]/).pop()}</span>
      </div>
      <button type="button" class="icon" aria-label="Close submission check" onclick={() => dialog.close()}><X size={18}/></button>
    </header>

    <div class="body">
      {const tone = $derived(report.verdict.tone)}
      {const VerdictIcon = $derived(icons[tone])}
      <div id="submission-verdict" class={["verdict", tone]} tabindex="-1" bind:this={verdict} role="status">
        <VerdictIcon size={20}/>
        <div>
          <strong>{report.verdict.title}</strong>
          <p>{report.verdict.text}</p>
        </div>
      </div>

      <div class="tally" role="group" aria-label="Checks by outcome">
        {#each severities as severity}
          <button type="button" class={tones[severity]} disabled={!report.counts[severity]} onclick={() => jump(severity)}>
            <span class="count">{report.counts[severity]}</span>
            <span>{groupTitles[severity]}</span>
          </button>
        {/each}
      </div>
      {#if selectable}<p class="hint">Select an entry to open it in the review.</p>{/if}

      {#each groups as [severity, checks] (severity)}
        {#if checks.length}
          <section class="group" aria-labelledby={`submission-${severity}`}>
            <h3 id={`submission-${severity}`} tabindex="-1" bind:this={headings[severity]}>
              {groupTitles[severity]} <span>{plural(checks.length, "check")}</span>
            </h3>
            {#each checks as check (check.id)}
              {const Icon = $derived(icons[severity])}
              {#if check.items.length || check.guidance}
                {const limit = $derived(shown[check.id] ?? step)}
                {const rest = $derived(check.items.length - limit)}
                <details class="check" data-check={check.id} open={isOpen(check)}
                  ontoggle={(event) => opened[check.id] = event.currentTarget.open}>
                  <summary>
                    <Icon class={tones[severity]} size={17}/>
                    <span class="title">
                      <strong>{check.title}</strong>
                      {#if check.items.length}<span class="number">{check.items.length}</span>{/if}
                    </span>
                    <ChevronDown class="disclosure" size={16}/>
                    <span class="text">{check.summary}</span>
                  </summary>
                  <div class="content">
                    {#if check.guidance}<p class="guidance">{check.guidance}</p>{/if}
                    {#if check.items.length}
                      <ul aria-label={check.title}>
                        {#each check.items.slice(0, limit) as item}
                          <li>
                            {#if item.entry}
                              <button type="button" class="item" onclick={() => item.entry && choose(item.entry)}>
                                <code>{item.key}</code><span class="note">{item.note}</span>
                              </button>
                            {:else}
                              <div class="item">
                                {#if item.key}<code>{item.key}</code>{/if}<span class="note">{item.note}</span>
                              </div>
                            {/if}
                          </li>
                        {/each}
                      </ul>
                      {#if rest > 0}
                        <div class="more">
                          <span>Showing {limit} of {check.items.length}</span>
                          <button type="button" onclick={() => shown[check.id] = limit + step}>Show {Math.min(step, rest)} more</button>
                          {#if rest > step}
                            <button type="button" onclick={() => shown[check.id] = check.items.length}>Show all</button>
                          {/if}
                        </div>
                      {/if}
                    {/if}
                  </div>
                </details>
              {:else}
                <div class="check plain" data-check={check.id}>
                  <Icon class={tones[severity]} size={17}/>
                  <span class="title"><strong>{check.title}</strong></span>
                  <span class="text">{check.summary}</span>
                </div>
              {/if}
            {/each}
          </section>
        {/if}
      {/each}
    </div>
  </div>
</dialog>

<style>
  dialog.submission {
    width: min(780px, 94vw);
    max-width: none;
    max-height: min(88dvh, 940px);
    padding: 0;
    border-radius: 12px;
    overflow: hidden;
  }
  dialog.submission[open] {
    display: flex;
  }
  .frame {
    display: flex;
    flex-direction: column;
    min-height: 0;
    width: 100%;
  }
  header {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 16px 20px 14px 24px;
    border-bottom: 1px solid var(--line);
  }
  .heading {
    display: flex;
    align-items: baseline;
    gap: 12px;
    min-width: 0;
  }
  .file {
    color: var(--muted);
    font-size: 13px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    overscroll-behavior: contain;
    padding: 20px 24px 28px;
  }
  .verdict {
    display: flex;
    gap: 12px;
    align-items: flex-start;
    padding: 14px 16px;
    border-radius: 9px;
    background: #eef1ed;
    color: #3e4c4d;
  }
  .verdict:focus {
    outline: none;
  }
  .verdict strong {
    display: block;
    font-size: 16px;
    font-weight: 630;
    letter-spacing: -0.2px;
  }
  .verdict p {
    margin-top: 2px;
    color: inherit;
    font-size: 13px;
  }
  .verdict.block {
    background: #fcece9;
    color: #832720;
  }
  .verdict.review {
    background: #fbf0dc;
    color: #7a4608;
  }
  .verdict.pass {
    background: var(--tint);
    color: #135e52;
  }
  .tally {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 8px;
    margin-top: 14px;
  }
  .tally button {
    flex-direction: column;
    align-items: flex-start;
    gap: 0;
    padding: 8px 12px;
    min-height: 0;
    font-weight: 500;
    color: #49585a;
  }
  .tally button:disabled {
    background: white;
    color: #8a9494;
  }
  .tally .count {
    font-size: 20px;
    font-weight: 620;
    line-height: 1.3;
  }
  .tally .red .count {
    color: #b33831;
  }
  .tally .amber .count {
    color: #985200;
  }
  .tally .teal .count {
    color: var(--teal);
  }
  .tally button:disabled .count {
    color: inherit;
  }
  .hint {
    margin-top: 10px;
    color: var(--muted);
    font-size: 13px;
  }
  .group {
    margin-top: 24px;
  }
  h3 {
    font-size: 15px;
    font-weight: 600;
    margin-bottom: 8px;
    scroll-margin-top: 8px;
  }
  h3 span {
    color: var(--muted);
    margin-left: 5px;
    font-size: 13px;
    font-weight: 450;
  }
  h3:focus {
    outline: none;
  }
  .check {
    border: 1px solid var(--line);
    border-radius: 9px;
  }
  .check + .check {
    margin-top: 8px;
  }
  summary,
  .plain {
    display: grid;
    grid-template-columns: 17px minmax(0, 1fr) auto;
    column-gap: 10px;
    row-gap: 2px;
    align-items: center;
    padding: 11px 14px;
  }
  summary {
    cursor: pointer;
    list-style: none;
    font-weight: normal;
    color: inherit;
    border-radius: 8px;
  }
  summary::-webkit-details-marker {
    display: none;
  }
  summary:hover {
    background: #f6f8f6;
  }
  .title {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }
  .title strong {
    font-weight: 600;
  }
  .text {
    grid-column: 2 / -1;
    color: var(--muted);
    font-size: 13px;
  }
  .check :global(.disclosure) {
    color: var(--muted);
    transition: transform 120ms;
  }
  details[open] :global(.disclosure) {
    transform: rotate(180deg);
  }
  .content {
    padding: 0 14px 12px 41px;
  }
  .guidance {
    font-size: 13px;
    color: #364544;
    margin-bottom: 8px;
  }
  ul {
    list-style: none;
    margin: 0;
    padding: 0;
    border-top: 1px solid var(--line);
  }
  li {
    border-bottom: 1px solid var(--line);
  }
  .item {
    display: grid;
    grid-template-columns: minmax(0, 38%) minmax(0, 1fr);
    gap: 12px;
    align-items: baseline;
    width: 100%;
    padding: 7px 8px;
    font-size: 13px;
    text-align: left;
    white-space: normal;
  }
  button.item {
    justify-content: stretch;
    border: none;
    border-radius: 0;
    background: transparent;
    font-weight: normal;
    min-height: 0;
  }
  button.item:hover:enabled {
    background: #f0f4f2;
  }
  .item code {
    font-weight: 600;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  button.item code {
    color: var(--teal);
  }
  .note {
    color: #485758;
    overflow-wrap: anywhere;
  }
  .more {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 8px;
    margin-top: 10px;
    font-size: 12px;
    color: var(--muted);
  }
  .more span {
    margin-right: auto;
  }
  .more button {
    font-size: 12px;
    min-height: 30px;
    padding: 5px 10px;
  }
  @media (prefers-reduced-motion: reduce) {
    .check :global(.disclosure) {
      transition: none;
    }
  }
  @media (max-width: 719px) {
    dialog.submission {
      width: 100%;
      height: 100dvh;
      max-height: none;
      margin: 0;
      border: none;
      border-radius: 0;
    }
    header {
      padding: 10px 12px 10px 16px;
    }
    .heading {
      flex-direction: column;
      gap: 0;
    }
    .body {
      padding: 16px 16px 28px;
    }
    .tally {
      grid-template-columns: repeat(2, minmax(0, 1fr));
    }
    .content {
      padding-left: 14px;
    }
    .item {
      grid-template-columns: minmax(0, 1fr);
      gap: 2px;
      padding-block: 9px;
    }
    .more span {
      flex-basis: 100%;
    }
  }
</style>
