/** Guard the browser's search, queue and response handling independently of network timing. */
import assert from "node:assert/strict";
import test from "node:test";
import * as fc from "fast-check";
import { safeParse } from "valibot";
import { type Entry, type Proposal, responses } from "./api.ts";
import * as review from "./review.ts";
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
    duplicate: false,
    rejected: [],
    invalid_doi: false,
    signatures: {},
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
  const result = { success: true, revision: "new", storage_key: "input", changed: [row("paper")] };
  assert.equal(safeParse(responses.mutation, result).success, true);
  for (const invalid of [
    { success: false },
    { revision: "" },
    { changed: [{}] },
    { storage_key: null },
  ]) {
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

test("duplicate rows appear under errors and never request ambiguous detail or offer fills", () => {
  const duplicate = row("twice", {
    duplicate: true,
    status: "confirmed",
    automatic: ["doi"],
    automatic_sources: { doi: "source" },
    fields_updated: ["doi"],
  });
  assert.equal(filters.Errors(duplicate), true);
  assert.equal(filters["Needs attention"](duplicate), true);
  assert.equal(filters.Verified(duplicate), false);
  assert.equal(badge(duplicate).label, "Duplicate");
  assert.equal(detailRequest(duplicate.key, "rev", false, duplicate.duplicate), undefined);
  assert.deepEqual(availableFills([duplicate], new Map(), new Set()), []);
});

test("deferred references stay independent from the queue", () => {
  const queued = new Set(["a"]);
  const deferred = new Set(["b"]);
  assert.equal(filters.Deferred(row("a"), queued, deferred), false);
  assert.equal(filters.Deferred(row("b"), queued, deferred), true);
});

test("queue scope spans all filtered pages and counts hidden fields separately from references", () => {
  const rows = Array.from({ length: 84 }, (_, index) => row(String(index)));
  const eligible = rows.map(({ key }) => ({ entry_key: key, field: "doi", source: "source" }));
  const hidden = [
    { entry_key: "0", field: "isbn", source: "source" },
    { entry_key: "0", field: "year", source: "source" },
  ];
  const queue = [...hidden, { entry_key: "4", field: "url", source: "source" }];
  const scope = review.queueScope(rows.slice(1), eligible, queue);
  assert.deepEqual(scope.available, eligible.slice(1));
  assert.deepEqual(scope.hidden, hidden);
  assert.equal(review.fieldCount(queue), "3 fields in 2 references");
  assert.equal(review.fieldCount(hidden), "2 fields in 1 reference");
  assert.deepEqual(review.queueScope([], eligible, queue), { available: [], hidden: queue });
});

test("undo always targets the submitted fields, including after every affected row was filtered out", async () => {
  await fc.assert(
    fc.property(
      fc.array(fc.record({ entry_key: fc.string(), field: fc.string(), source: fc.string() })),
      (changes) => {
        assert.deepEqual(review.undoFor({ changes }), {
          restores: changes.map(({ entry_key, field }) => ({ entry_key, field })),
        });
      },
    ),
  );
  assert.deepEqual(
    review.undoFor({
      entry_key: "paper",
      accepted_fields: ["title"],
      selected_sources: { title: "source" },
    }),
    {
      restores: [{ entry_key: "paper", field: "title" }],
    },
  );
  assert.deepEqual(review.undoFor({ entry_key: "paper", rejected_fields: ["title", "doi"] }), {
    restores: [
      { entry_key: "paper", field: "title" },
      { entry_key: "paper", field: "doi" },
    ],
  });
});

test("only session rejections can skip preview, including their undo", () => {
  const rows = [row("paper", { rejected: ["title"] })];
  const rejection = { entry_key: "paper", rejected_fields: ["title"] };
  const restore = { entry_key: "paper", field: "title" };
  assert.equal(review.needsPreview(rejection, rows), false);
  assert.equal(review.needsPreview({ restores: [restore] }, rows), false);
  assert.equal(review.needsPreview({ restores: [restore] }, []), true);
  assert.equal(
    review.needsPreview({ restores: [restore, { entry_key: "paper", field: "year" }] }, rows),
    true,
  );
  assert.equal(review.needsPreview({ changes: [{ ...restore, source: "source" }] }, rows), true);
  assert.equal(
    review.needsPreview(
      { entry_key: "paper", accepted_fields: ["year"], selected_sources: { year: "source" } },
      rows,
    ),
    true,
  );
});

test("a listing must identify where changes will go and preserve citation data", () => {
  const listing = {
    progress: { running: false, completed: 1, total: 1 },
    entries: [row("paper")],
    issues: [],
    offline: false,
    file: "input.bib",
    destination: "/project/enriched.bib",
    in_place: false,
    storage_key: "input",
    citations: {
      file: "main.aux",
      undefined: [],
      unused: ["paper"],
      wildcard: false,
      error: "",
      keys: [],
    },
    revision: "v",
  };
  const parsed = safeParse(responses.entries, listing);
  assert.ok(parsed.success);
  assert.deepEqual(parsed.output, listing);
  for (const invalid of [{ destination: null }, { in_place: "false" }, { citations: {} }]) {
    assert.equal(safeParse(responses.entries, { ...listing, ...invalid }).success, false);
  }
  assert.ok(safeParse(responses.entries, { ...listing, citations: null }).success);
});

test("a malformed preview cannot enable confirmation", () => {
  const payload = { revision: "v", diff: "+ title = {Paper}" };
  assert.ok(safeParse(responses.preview, payload).success);
  for (const invalid of [{ revision: "" }, { diff: null }, { diff: 1 }]) {
    assert.equal(safeParse(responses.preview, { ...payload, ...invalid }).success, false);
  }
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
