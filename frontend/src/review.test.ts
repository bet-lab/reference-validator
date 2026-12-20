/** Guard the browser's search, queue and response handling independently of network timing. */
import assert from "node:assert/strict";
import test from "node:test";
import * as fc from "fast-check";
import { safeParse } from "valibot";
import { type Entry, type Proposal, responses } from "./api.ts";
import {
  availableFills,
  badge,
  detailRequest,
  fieldId,
  filters,
  mergeRows,
  nextAttention,
  pageStart,
  search,
} from "./review.ts";

/** A completed offline lookup with no local findings, overridden per case. */
function row(key: string, overrides: Partial<Entry> = {}): Entry {
  return {
    key,
    line: 1,
    title: "Solar design",
    year: "2023",
    author: "Kim, A",
    doi: "10.1234/book",
    status: "skipped",
    attention: false,
    failed: false,
    checking: false,
    errors: 0,
    warnings: 0,
    saved_count: 0,
    automatic: [],
    automatic_sources: {},
    fields_updated: [],
    fields_different: [],
    fields_conflict: [],
    ...overrides,
  };
}

test("local errors require attention even when all providers were skipped", () => {
  const skipped = row("clear");
  const missingYear = row("broken", { errors: 1 });
  assert.equal(filters["Needs attention"](missingYear), true);
  assert.equal(filters.Errors(missingYear), true);
  assert.equal(badge(missingYear).label, "Error");
  assert.equal(filters.Verified(skipped), false);
  assert.equal(badge(skipped).label, "Skipped");
  assert.equal(filters.Verified(row("clean", { status: "confirmed" })), true);
});

test("mixed case, multiple terms and identifiers narrow results without changing source order", () => {
  const rows = [row("z"), row("a"), row("b", { year: "2025" })];
  assert.deepEqual(search(rows, "  kIM  SOLAr 2023 "), rows.slice(0, 2));
  assert.deepEqual(search(rows, "10.1234/BOOK"), rows);
  assert.deepEqual(search(rows, "z"), [rows[0]]);
});

test("next review wraps only among other filtered references requiring attention", () => {
  const results = [row("first", { attention: true }), row("middle"), row("last", { failed: true })];
  assert.equal(nextAttention(results, 0), 2);
  assert.equal(nextAttention(results, 2), 0);
  assert.equal(nextAttention(results.slice(0, 2), 0), -1);
  assert.equal(nextAttention([], 0), -1);
});

test("batch selection excludes queued, existing, disputed and individually selected alternatives", () => {
  const entry = row("paper", {
    status: "confirmed",
    attention: true,
    fields_updated: ["doi", "volume", "pages", "url", "publisher"],
    fields_conflict: ["journal"],
    fields_different: ["year"],
    automatic: ["volume", "doi", "pages", "url"],
    automatic_sources: { volume: "crossref", doi: "datacite", pages: "crossref", url: "zenodo" },
  });
  const alternative: Proposal = {
    source: "datacite",
    original: "",
    value: "11--18",
    reason: "Alternate source",
    automatic: false,
    selectable: true,
  };
  const selected = new Map([[fieldId("paper", "pages"), alternative]]);
  const queued = new Set([fieldId("paper", "doi")]);
  assert.deepEqual(availableFills([entry], selected, queued), [
    { entry_key: "paper", field: "volume", source: "crossref" },
    { entry_key: "paper", field: "url", source: "zenodo" },
  ]);
});

test("arbitrary citekeys and field names remain distinct when excluding queued fields", async () => {
  await fc.assert(
    fc.property(fc.string(), fc.string(), fc.string(), (key, field, suffix) => {
      const left = fieldId(key, `${field}:${suffix}`);
      const right = fieldId(`${key}:${field}`, suffix);
      assert.notEqual(left, right);
    }),
  );
});

test("a mutation receipt replaces affected rows without dropping other search results", () => {
  const first = row("a");
  const last = row("b");
  const updated = row("a", { saved_count: 1, status: "confirmed" });
  assert.deepEqual(mergeRows([first, last], [updated]), [updated, last]);
});

test("malformed receipts never acknowledge pending changes", async () => {
  const result = { success: true, revision: "new", changed: [row("paper")] };
  assert.equal(safeParse(responses.mutation, result).success, true);
  for (const invalid of [{ success: false }, { revision: "" }, { changed: [{}] }]) {
    assert.equal(safeParse(responses.mutation, { ...result, ...invalid }).success, false);
  }
  await fc.assert(
    fc.property(fc.jsonValue(), (input) => {
      const parsed = safeParse(responses.mutation, input);
      if (parsed.success) assert.equal(parsed.output.success, true);
      else assert.ok(parsed.issues.length);
    }),
  );
});

test("preview details supply their own heading, match and field groups between list updates", () => {
  const result = safeParse(responses.entry, {
    ...row("paper", { title: "Latest paper", line: 17, status: "confirmed" }),
    entry_key: "paper",
    revision: "preview-2",
    reason: "Identifier and title agree",
    fields_conflict: { journal: { bibtex: "Local", api: "New" } },
    fields_different: {},
    proposals: {},
    applied: {},
    rejected: [],
    fields_identical: {},
    fields_not_in_api: {},
    field_sources: {},
    evidence: {},
    all_sources_data: {},
    messages: [],
    lint_messages: [],
  });
  assert.ok(result.success);
  assert.equal(result.output.status, "confirmed");
  assert.equal(result.output.title, "Latest paper");
  assert.equal(result.output.line, 17);
  assert.deepEqual(result.output.fields_conflict, { journal: { bibtex: "Local", api: "New" } });
});

test("navigation waits for an edit receipt and accepts only the resulting revision", () => {
  assert.equal(detailRequest("other", "before", true), undefined);
  const after = detailRequest("other", "receipt", false);
  assert.ok(after);
  assert.equal(after.key, "other");
  assert.equal(after.accepts("receipt"), true);
  assert.equal(after.accepts("other-tab"), false);
});

test("preview details can advance during validation, but the final review cannot drift", () => {
  const preview = detailRequest("paper", undefined, false);
  assert.ok(preview);
  assert.equal(preview.accepts("preview-2"), true);
  const final = detailRequest("paper", "final", false);
  assert.ok(final);
  assert.equal(final.accepts("preview-2"), false);
});

test("new matches preserve the requested page until explicit navigation or the page disappears", () => {
  assert.equal(pageStart(79, 80), 0);
  assert.equal(pageStart(79, 81), 0);
  assert.equal(pageStart(80, 81), 80);
  assert.equal(pageStart(81, 80), 0);
  assert.equal(pageStart(80, 0), 0);
});
