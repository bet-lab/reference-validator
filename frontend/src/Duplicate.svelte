<script lang="ts">
  /** Read-only comparison of every declaration that shares one citekey. Uses list data only. */
  import CircleAlert from "@lucide/svelte/icons/circle-alert";
  import type { Entry } from "./api.ts";

  let { entries }: { entries: Entry[] } = $props();

  const fields = [
    ["Title", "title"],
    ["Author", "author"],
    ["Year", "year"],
    ["DOI", "doi"],
  ] as const;
  type Field = (typeof fields)[number][1];

  /** Ignore case, braces and spacing so formatting alone does not count as a difference. */
  const normalize = (value: string) => value.replace(/[{}]/g, "").replace(/\s+/g, " ").trim().toLowerCase();
  const differs = $derived(new Set(fields.map(([, field]) => field).filter((field: Field) =>
    new Set(entries.map((entry) => normalize(entry[field]))).size > 1)));
  const key = $derived(entries[0]?.key ?? "");
  const same = $derived(differs.size === 0);
  const where = (entry: Entry | undefined) => !entry || entry.line === null ? "an unknown line" : `line ${entry.line}`;
  /** Name differing fields in running text. */
  const named = $derived(fields.filter(([, field]) => differs.has(field))
    .map(([label]) => label === "DOI" ? label : label.toLowerCase()).join(", "));
  // Alphabetic suffixes are the usual way to separate works by the same author and year.
  const suggestion = $derived(/\d$/.test(key) ? `${key}b` : `${key}-2`);
</script>

<article>
  <div class="meta">
    <code>{key}</code>
    <span>Declared {entries.length} times</span>
  </div>
  <h1>Duplicate citekey</h1>
  <p class="byline">
    {entries.length} entries in the bibliography use <code>{key}</code>.
  </p>

  <section class="guidance" aria-labelledby="duplicate-fix">
    <div class="finding">
      <CircleAlert class="red" size={17}/>
      <div>
        <strong class="red">Error</strong>
        BibTeX and Biber use only one of these declarations, so citations to <code>{key}</code> can
        resolve to the wrong work. Editing in this review is disabled until every citekey is unique.
      </div>
    </div>
    <h2 id="duplicate-fix">How to fix it</h2>
    <ol>
      <li>
        {#if same}
          These declarations share a title, author, year and DOI, so they likely describe the same
          work.
        {:else}
          These declarations differ in {named}.
        {/if}
        Compare every field of the declarations at
        {entries.map((entry) => where(entry)).join(", ")} in the .bib file. This view compares only title, author, year and DOI.
      </li>
      <li>
        If they describe the same work, choose one to keep, copy into it any field that only the
        others contain, then delete the others.
      </li>
      <li>
        If they describe different works, give each a unique citekey, such as
        <code>{suggestion}</code>, and update the <code>\cite</code> commands that refer to it.
      </li>
      <li>Save the .bib file and restart the validator to review the corrected bibliography.</li>
    </ol>
  </section>

  <section aria-labelledby="duplicate-compare">
    <h2 id="duplicate-compare" class="section-heading">Declarations <span>{entries.length}</span></h2>
    <div class="declarations">
      {#each entries as entry, index}
        <section class="declaration" aria-label={`Declaration ${index + 1}, ${where(entry)}`}>
          <header>
            <strong>{entry.line === null ? "Line unknown" : `Line ${entry.line}`}</strong>
            <span>{index === 0 ? "First declaration" : `Declaration ${index + 1}`}</span>
          </header>
          <dl>
            {#each fields as [label, field]}
              <div class={{ differs: differs.has(field) }}>
                <dt>
                  {label}
                  {#if differs.has(field)}<span class="marker amber">Differs</span>{/if}
                </dt>
                <dd>
                  {#if entry[field]}{entry[field]}{:else}<span class="missing">Missing</span>{/if}
                  {#if field === "doi" && entry.invalid_doi}<span class="marker red">Invalid</span>{/if}
                </dd>
              </div>
            {/each}
          </dl>
        </section>
      {/each}
    </div>
  </section>
</article>

<style>
  .byline code {
    font-size: 14px;
  }
  .guidance {
    background: var(--paper);
    border: 1px solid var(--line);
    border-radius: 9px;
    padding: 12px 16px 14px;
    margin: 22px 0 28px;
    color: #485758;
    font-size: 13px;
  }
  .guidance h2 {
    font-size: 14px;
    margin: 12px 0 6px;
    padding-top: 10px;
    border-top: 1px solid var(--line);
  }
  ol {
    margin: 0;
    padding-left: 20px;
    display: grid;
    gap: 6px;
  }
  .section-heading {
    margin-bottom: 13px;
  }
  /* A header plus one row per field. Subgrid keeps rows aligned across declarations. */
  .declarations {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
    gap: 14px;
    align-items: stretch;
  }
  .declaration {
    display: grid;
    grid-row: span 5;
    grid-template-rows: subgrid;
    border: 1px solid var(--line);
    border-radius: 9px;
    overflow: hidden;
  }
  header {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 16px;
    background: var(--paper);
    border-bottom: 1px solid var(--line);
    font-size: 13px;
  }
  header span {
    color: var(--muted);
    font-size: 12px;
  }
  dl {
    display: grid;
    grid-row: span 4;
    grid-template-rows: subgrid;
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }
  dl div {
    padding: 10px 16px;
    min-width: 0;
  }
  dl div + div {
    border-top: 1px solid var(--line);
  }
  dl div.differs {
    background: #fdf8ee;
  }
  dt {
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 11px;
    font-weight: 620;
    letter-spacing: 0.055em;
    text-transform: uppercase;
    color: #566365;
  }
  dt .marker {
    letter-spacing: 0;
    text-transform: none;
  }
  dd {
    margin-top: 4px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
  }
  dd .marker {
    margin-left: 8px;
  }
  .missing {
    color: var(--muted);
    font-style: italic;
  }
</style>
