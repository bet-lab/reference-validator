/** The submission check must never report a clearance for checks that did not run. */
import assert from "node:assert/strict";
import test from "node:test";
import type { Entry, Review } from "./api.ts";
import { type Check, ownErrors, preflight } from "./preflight.ts";

/** A confirmed entry with a DOI and no findings, overridden per case. */
function row(key: string, overrides: Partial<Entry> = {}): Entry {
  return {
    key,
    line: 1,
    title: "Solar design",
    year: "2023",
    author: "Kim, A",
    doi: "10.1234/book",
    status: "confirmed",
    attention: false,
    failed: false,
    checking: false,
    duplicate: false,
    invalid_doi: false,
    rejected: [],
    signatures: {},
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

type Citations = NonNullable<Review["citations"]>;

function snapshot(entries: Entry[], overrides: Partial<Review> = {}): Review {
  const keys = entries.map((e) => e.key);
  const citations: Citations = {
    file: "paper.aux",
    keys,
    undefined: [],
    unused: [],
    wildcard: false,
    error: "",
  };
  return {
    progress: { running: false, completed: entries.length, total: entries.length },
    entries,
    issues: [],
    offline: false,
    file: "references.bib",
    destination: "references.bib",
    in_place: true,
    storage_key: "review",
    revision: "1",
    citations,
    ...overrides,
  };
}

function find(checks: Check[], id: string) {
  const found = checks.find((c) => c.id === id);
  assert.ok(found, `missing check ${id}`);
  return found;
}

test("a clean, cited and confirmed bibliography is ready", () => {
  const result = preflight(snapshot([row("a"), row("b", { line: 9 })]));
  assert.equal(result.verdict.tone, "pass");
  assert.equal(result.verdict.title, "Ready to submit");
  assert.equal(result.counts.block + result.counts.review + result.counts.unchecked, 0);
  assert.ok(result.checks.every((c) => c.severity === "pass" && !c.items.length));
  assert.equal(find(result.checks, "unconfirmed").severity, "pass");
});

test("metadata matches only pass when every entry was checked and confirmed", () => {
  const confirmed = row("ok");
  const failed = row("failure", { failed: true, status: "unverified" });
  const scenarios = {
    "all failed": snapshot([failed]),
    "some failed": snapshot([confirmed, failed]),
    "some skipped": snapshot([confirmed, row("skipped", { status: "skipped" })]),
    incomplete: snapshot([confirmed], { progress: { running: false, completed: 1, total: 2 } }),
    offline: snapshot([confirmed], { offline: true }),
  };
  for (const [scenario, review] of Object.entries(scenarios)) {
    const result = preflight(review);
    assert.ok(
      !result.checks.some((c) => c.id === "unconfirmed" && c.severity === "pass"),
      scenario,
    );
  }
});

test("an absent citation file prevents an all-clear", () => {
  const result = preflight(snapshot([row("a")], { citations: null }));
  assert.equal(result.verdict.tone, "unchecked");
  assert.notEqual(result.verdict.title, "Ready to submit");
  assert.equal(find(result.checks, "citations").severity, "unchecked");
});

test("offline lookups are reported as not run, not as confirmed", () => {
  const entries = [row("a", { status: "skipped" }), row("b", { status: "skipped" })];
  const result = preflight(snapshot(entries, { offline: true }));
  assert.ok(!result.checks.some((check) => check.id === "failed"));
  const skipped = find(result.checks, "skipped");
  assert.equal(skipped.severity, "unchecked");
  assert.match(skipped.summary, /offline/);
  assert.equal(
    result.checks.find((c) => c.id === "unconfirmed"),
    undefined,
  );
  assert.equal(
    result.checks.find((c) => c.id === "proposals"),
    undefined,
  );
  assert.notEqual(result.verdict.tone, "pass");
});

test("duplicate keys are listed per declaration without counting as other errors", () => {
  const first = row("dup", { line: 3, duplicate: true, errors: 1 });
  const second = row("dup", { line: 20, duplicate: true, errors: 2 });
  const result = preflight(
    snapshot([first, second, row("ok")], {
      issues: [
        "line 20, column 1: duplicate citekey dup (first at line 3, column 1)",
        "Duplicate citekeys: dup",
      ],
    }),
  );
  const duplicates = find(result.checks, "duplicates");
  assert.equal(duplicates.severity, "block");
  assert.deepEqual(
    duplicates.items.map((i) => i.note),
    ["line 3 · Declared more than once", "line 20 · Declared more than once"],
  );
  assert.equal(ownErrors(first), 0);
  assert.deepEqual(
    find(result.checks, "errors").items.map((i) => i.entry),
    [second],
  );
  // The server's summary issue duplicates the dedicated check.
  assert.equal(
    result.checks.find((c) => c.id === "issues"),
    undefined,
  );
  assert.equal(result.verdict.tone, "block");
});

test("invalid DOIs block, missing DOIs need review", () => {
  const result = preflight(
    snapshot([row("bad", { invalid_doi: true, doi: "doi.org/x" }), row("none", { doi: " " })]),
  );
  assert.equal(find(result.checks, "invalid-doi").severity, "block");
  assert.equal(find(result.checks, "invalid-doi").items[0]?.note, "line 1 · doi.org/x");
  assert.equal(find(result.checks, "missing-doi").severity, "review");
  assert.equal(find(result.checks, "missing-doi").items[0]?.key, "none");
});

test("undefined citekeys are not selectable, unused entries are", () => {
  const entries = [row("used"), row("spare", { line: 7 })];
  const citations: Citations = {
    file: "paper.bcf",
    keys: ["used", "ghost", "alias1"],
    undefined: ["ghost"],
    unused: ["spare"],
    wildcard: false,
    error: "",
  };
  const result = preflight(snapshot(entries, { citations }));
  const missing = find(result.checks, "undefined");
  assert.equal(missing.severity, "block");
  assert.deepEqual(missing.items, [{ key: "ghost", note: "No matching entry" }]);
  const unused = find(result.checks, "unused");
  assert.equal(unused.severity, "review");
  assert.equal(unused.items[0]?.entry, entries[1]);
  const aliases = find(result.checks, "aliases");
  assert.deepEqual(
    aliases.items.map((i) => i.key),
    ["alias1"],
  );
});

test("entries absent from a root .aux are scoped to that file and may be cited elsewhere", () => {
  const entries = [row("root"), row("chapter")];
  const result = preflight(
    snapshot(entries, {
      citations: {
        file: "main.aux",
        keys: ["root"],
        undefined: [],
        unused: ["chapter"],
        wildcard: false,
        error: "",
      },
    }),
  );
  const unused = find(result.checks, "unused");
  assert.match(unused.summary, /main\.aux/u);
  assert.match(unused.guidance, /child \.aux files/u);
  assert.match(unused.items[0]?.note ?? "", /citation file/u);
  assert.match(find(result.checks, "undefined").summary, /main\.aux/u);
});

test("successful citation coverage is scoped to the supplied file", () => {
  const result = preflight(snapshot([row("root")]));
  assert.match(find(result.checks, "unused").summary, /paper\.aux/u);
});

test("a wildcard citation cannot identify unused entries", () => {
  const citations: Citations = {
    file: "paper.aux",
    keys: [],
    undefined: [],
    unused: [],
    wildcard: true,
    error: "",
  };
  const result = preflight(snapshot([row("a")], { citations }));
  assert.equal(find(result.checks, "unused").severity, "unchecked");
  assert.notEqual(result.verdict.tone, "pass");
});

test("an unreadable citation file blocks and reports its error", () => {
  const citations: Citations = {
    file: "paper.aux",
    keys: [],
    undefined: [],
    unused: [],
    wildcard: false,
    error: "Malformed \\citation on line 4",
  };
  const result = preflight(snapshot([row("a")], { citations }));
  const failed = find(result.checks, "citations");
  assert.equal(failed.severity, "block");
  assert.equal(failed.title, "Citation file not read");
  assert.equal(failed.summary, "Malformed \\citation on line 4");
  assert.ok(!result.checks.some((c) => ["undefined", "unused", "aliases"].includes(c.id)));
});

test("an ambiguous alias does not hide other missing citekeys, even with a wildcard", () => {
  const entries = [row("first"), row("second")];
  const citations: Citations = {
    file: "main.aux",
    keys: ["shared", "ghost"],
    undefined: ["ghost"],
    unused: [],
    wildcard: true,
    error: "Two entries claim the citation alias shared.",
  };
  const result = preflight(snapshot(entries, { citations }));
  const ambiguous = find(result.checks, "citations");
  assert.equal(ambiguous.severity, "block");
  assert.match(ambiguous.title, /ambiguous citation aliases/iu);
  assert.match(ambiguous.guidance, /ids/u);
  const missing = find(result.checks, "undefined");
  assert.equal(missing.severity, "block");
  assert.match(missing.summary, /main\.aux/u);
  assert.deepEqual(
    missing.items.map((i) => i.key),
    ["ghost"],
  );
  assert.ok(!result.checks.some((c) => ["unused", "aliases"].includes(c.id)));

  const aliasOnly = preflight(
    snapshot(entries, { citations: { ...citations, keys: ["shared"], undefined: [] } }),
  );
  assert.ok(!aliasOnly.checks.some((c) => ["undefined", "unused", "aliases"].includes(c.id)));
});

test("pending proposals, failures, warnings and unconfirmed matches are separate checks", () => {
  const result = preflight(
    snapshot([
      row("p", { fields_conflict: ["title"], fields_updated: ["pages"], rejected: ["year"] }),
      row("f", { failed: true, status: "unverified" }),
      row("w", { warnings: 2 }),
      row("m", { status: "mismatch" }),
    ]),
  );
  const proposals = find(result.checks, "proposals");
  assert.equal(proposals.items[0]?.note, "line 1 · Conflict: title · Fill: pages");
  assert.match(proposals.summary, /1 rejected field is not counted/);
  assert.equal(find(result.checks, "failed").severity, "block");
  assert.deepEqual(
    find(result.checks, "unconfirmed").items.map((i) => i.key),
    ["m"],
  );
  assert.equal(find(result.checks, "warnings").items[0]?.note, "line 1 · 2 warnings");
});

test("a running review lists checking entries and withholds lookup passes", () => {
  const result = preflight(
    snapshot([row("a", { checking: true, status: "checking" }), row("b")], {
      progress: { running: true, completed: 1, total: 2 },
    }),
  );
  assert.equal(result.verdict.tone, "running");
  assert.deepEqual(
    find(result.checks, "running").items.map((i) => i.key),
    ["a"],
  );
  assert.equal(
    result.checks.find((c) => c.id === "proposals"),
    undefined,
  );
  assert.equal(
    result.checks.find((c) => c.id === "failed"),
    undefined,
  );
});

test("checks are ordered by severity and counted", () => {
  const result = preflight(
    snapshot([row("a", { errors: 1, warnings: 1 })], {
      citations: null,
      issues: ["Validation is incomplete."],
    }),
  );
  const order = result.checks.map((c) => c.severity);
  const ranks = order.map((s) => ["block", "review", "unchecked", "pass"].indexOf(s));
  assert.deepEqual(
    ranks,
    [...ranks].sort((x, y) => x - y),
  );
  assert.equal(result.counts.block, 2);
  assert.equal(find(result.checks, "issues").items[0]?.entry, undefined);
});

test("an empty bibliography is not ready", () => {
  const result = preflight(snapshot([]));
  assert.equal(find(result.checks, "empty").severity, "block");
  assert.equal(result.verdict.tone, "block");
});

test("editing locks that restate a dedicated check are not counted twice", () => {
  const citations: Citations = {
    file: "paper.aux",
    keys: [],
    undefined: [],
    unused: [],
    wildcard: false,
    error: "Malformed \\citation on line 4",
  };
  const result = preflight(
    snapshot([row("f", { failed: true, status: "unverified" })], {
      citations,
      issues: [
        "Check manuscript citations and reopen review. Malformed \\citation on line 4",
        "Validation is incomplete. Check failed entries before editing.",
        "Source changed on disk.",
      ],
    }),
  );
  assert.deepEqual(
    find(result.checks, "issues").items.map((i) => i.note),
    ["Source changed on disk."],
  );
  assert.equal(result.counts.block, 3);
});

test("a retryable failure only reports the failed lookup, without restart advice", () => {
  const result = preflight(
    snapshot([row("f", { failed: true, status: "unverified" })], {
      citations: null,
      retryable: true,
      issues: ["Retry failed checks before editing."],
    }),
  );
  assert.equal(find(result.checks, "failed").severity, "block");
  assert.ok(!result.checks.some((check) => check.id === "issues"));
  assert.equal(result.counts.block, 1);
});

test("successful citation parsing cannot hide unrelated source issues", () => {
  const result = preflight(
    snapshot([row("a")], { issues: ["line 8, column 1: unparsed declaration"] }),
  );
  assert.equal(result.verdict.tone, "block");
  assert.equal(
    find(result.checks, "issues").items[0]?.note,
    "line 8, column 1: unparsed declaration",
  );
});
