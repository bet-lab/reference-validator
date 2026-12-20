<script lang="ts">
  /** Read-only comparison of every declaration that shares one citekey. Uses list data only. */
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
  /** Describe the source location, including declarations without a known line. */
  const where = (entry: Entry) => entry.line === null ? "an unknown line" : `line ${entry.line}`;
  // Alphabetic suffixes are the usual way to separate works by the same author and year.
  const suggestion = $derived(/\d$/.test(key) ? `${key}b` : `${key}-2`);
</script>

<article>
  <h1>Duplicate citekey</h1>
  <p class="duplicate-summary">
    <code>{key}</code> appears at
    {#each entries as entry, index}
      <a href={`#declaration-${index + 1}`}>{where(entry)}</a>{index < entries.length - 1 ? ", " : "."}
    {/each}
    Duplicate keys can misdirect citations. Review is read-only until the keys are unique.
  </p>

  <section aria-labelledby="duplicate-compare">
    <h2 id="duplicate-compare" class="section-heading">Declarations</h2>
    <div class="declarations">
      {#each entries as entry, index}
        <section class="declaration" id={`declaration-${index + 1}`} aria-label={`Declaration ${index + 1}, ${where(entry)}`}>
          <header>
            <strong>{entry.line === null ? "Line unknown" : `Line ${entry.line}`}</strong>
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

  <details class="guidance">
    <summary>Fix the duplicate citekey in the .bib file</summary>
    <ol>
      <li>Compare every field in the .bib file to determine whether the declarations refer to the same work. The comparison above shows title, author, year and DOI.</li>
      <li>If they describe the same work, choose one declaration to keep and copy into it any fields that only the others contain. Delete the redundant declarations in the .bib file.</li>
      <li>If they describe different works, give each work a unique citekey, such as <code>{suggestion}</code>, and update the affected <code>\cite</code> commands.</li>
      <li>Save the .bib file and restart the validator to review the corrected bibliography.</li>
    </ol>
  </details>
</article>

<style>
  h1 {
    margin-top: 0;
  }
  .duplicate-summary {
    margin: 0 0 16px;
    color: #4e6060;
    line-height: 1.5;
  }
  .duplicate-summary code,
  .duplicate-summary a {
    color: var(--teal);
  }
  .guidance {
    background: var(--paper);
    border: 1px solid var(--line);
    border-radius: 9px;
    padding-inline: 16px;
    margin-top: 18px;
    color: #485758;
    font-size: 13px;
  }
  .guidance summary {
    padding-block: 12px;
  }
  ol {
    margin: 0 0 14px;
    padding-left: 20px;
    display: grid;
    gap: 6px;
  }
  .section-heading {
    margin-bottom: 10px;
  }
  /* A header plus one row per field. Subgrid keeps rows aligned across declarations. */
  .declarations {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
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
    padding: 8px 14px;
    background: var(--paper);
    border-bottom: 1px solid var(--line);
    font-size: 13px;
  }
  dl {
    display: grid;
    grid-row: span 4;
    grid-template-rows: subgrid;
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }
  dl div {
    padding: 8px 14px;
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
