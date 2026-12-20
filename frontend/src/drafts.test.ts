/** Exercise the browser storage boundary without giving the test access to a user's drafts. */
import assert from "node:assert/strict";
import test, { afterEach, beforeEach } from "node:test";
import type { Entry, Review } from "./api.ts";
import { clearDraft, readDraft, writeDraft } from "./drafts.ts";

const original = Object.getOwnPropertyDescriptor(globalThis, "localStorage");
beforeEach(() => {
  // Node's in-memory Web Storage implements the same interface without a backing file.
  Object.defineProperty(globalThis, "localStorage", { configurable: true, value: sessionStorage });
});
afterEach(() => {
  sessionStorage.clear();
  if (original) Object.defineProperty(globalThis, "localStorage", original);
  else Reflect.deleteProperty(globalThis, "localStorage");
});

const fill = { entry_key: "paper", field: "volume", source: "crossref" };
const signatures = { volume: "a".repeat(64), journal: "b".repeat(64) };
const rejection = { entry_key: "paper", field: "journal", signature: signatures.journal };

function row(overrides: Partial<Entry> = {}): Entry {
  return {
    key: "paper",
    line: 4,
    title: "Private title",
    author: "Lee, Jane",
    year: "2025",
    doi: "10.1234/private",
    status: "confirmed",
    checking: false,
    failed: false,
    attention: true,
    duplicate: false,
    invalid_doi: false,
    errors: 0,
    warnings: 0,
    saved_count: 0,
    fields_updated: ["volume"],
    automatic: ["volume"],
    automatic_sources: { volume: "crossref" },
    fields_different: [],
    fields_conflict: ["journal"],
    rejected: [],
    signatures,
    ...overrides,
  };
}

function review(...entries: Entry[]): Review {
  return {
    entries,
    file: "/private/manuscript/library.bib",
    destination: "/private/manuscript/output.bib",
    in_place: false,
    citations: null,
    offline: false,
    revision: "temporary-review",
    storage_key: "1".repeat(64),
    issues: [],
    progress: { running: false, completed: entries.length, total: entries.length },
  };
}

function storageKey() {
  const key = localStorage.key(0);
  assert.ok(key);
  return key;
}

test("only explicit identifiers and signatures survive a reload, in queue order", (t) => {
  const savedAt = Date.now();
  t.mock.method(Date, "now", () => savedAt);
  const other = row({ key: "other" });
  const second = { ...fill, entry_key: other.key };
  const prior = review(row({ rejected: ["journal", "journal"], fields_conflict: [] }), other);
  const extra = { ...fill, value: "private volume", query: "search terms", payload: prior };
  assert.ok(writeDraft(prior, [second, extra, fill], ["other", "missing", "other"]));
  const key = storageKey();
  assert.ok(key.endsWith(prior.storage_key));
  assert.ok(!key.includes(prior.file));
  const raw = localStorage.getItem(key);
  assert.ok(raw);
  assert.deepEqual(JSON.parse(raw), {
    savedAt,
    queue: [second, fill].map((item) => ({ ...item, signature: signatures.volume })),
    rejected: [rejection],
    deferred: ["other"],
  });
  const current = { ...review(row(), other), revision: "new-review" };
  assert.deepEqual(readDraft(current), {
    queue: [second, fill],
    rejected: [rejection],
    deferred: ["other"],
  });
  assert.deepEqual(readDraft(prior)?.rejected, []);
  assert.equal(localStorage.getItem(key), raw);
});

test("a fill still requires the same source, signature and pending automatic status", () => {
  assert.ok(writeDraft(review(row()), [fill], []));
  for (const change of [
    { automatic_sources: { volume: "datacite" } },
    { signatures: { ...signatures, volume: "changed" } },
    { signatures: {} },
    { automatic: [] },
    { fields_updated: [] },
    { fields_different: ["volume"] },
    { fields_conflict: ["volume"] },
    { rejected: ["volume"] },
  ])
    assert.equal(readDraft(review(row(change))), null);
  assert.deepEqual(readDraft(review(row()))?.queue, [fill]);
});

test("only matching pending rejections are offered, never already rejected or saved fields", () => {
  const prior = review(row({ rejected: ["journal"], fields_conflict: [] }));
  assert.ok(writeDraft(prior, [], []));
  assert.equal(readDraft(prior), null);
  assert.equal(readDraft(review(row({ signatures: { ...signatures, journal: "changed" } }))), null);
  assert.equal(readDraft(review(row({ fields_conflict: [], saved_count: 1 }))), null);
  for (const group of ["fields_conflict", "fields_different", "fields_updated"]) {
    const pending = row({ fields_conflict: [], [group]: ["journal"] });
    assert.deepEqual(readDraft(review(pending))?.rejected, [rejection]);
  }
});

test("unknown and ambiguous keys drop out without losing independent choices", () => {
  const other = row({ key: "other" });
  const prior = review(row({ rejected: ["journal"], fields_conflict: [] }), other);
  assert.ok(writeDraft(prior, [fill], ["paper", "other"]));
  for (const current of [
    review(other),
    review(row({ duplicate: true }), other),
    review(row(), row(), other),
  ]) {
    assert.deepEqual(readDraft(current), { queue: [], rejected: [], deferred: ["other"] });
  }
});

test("incomplete and read-only snapshots cannot replace or resume choices", () => {
  const done = review(row());
  assert.ok(writeDraft(done, [fill], []));
  for (const current of [
    { ...done, progress: { ...done.progress, running: true } },
    { ...done, progress: { ...done.progress, completed: 0 } },
    { ...done, entries: [] },
    review(row({ checking: true })),
    { ...done, issues: ["Validation failed"] },
  ]) {
    assert.equal(readDraft(current), null);
    assert.equal(writeDraft(current, [], []), false);
  }
  assert.deepEqual(readDraft(done)?.queue, [fill]);
});

test("scope, discard and empty drafts are isolated by the opaque server key", () => {
  const first = review(row());
  const other = { ...first, storage_key: "2".repeat(64) };
  assert.ok(writeDraft(first, [fill], []));
  assert.equal(readDraft(other), null);
  assert.ok(writeDraft(other, [], ["paper"]));
  for (const storage_key of ["", first.file, "z".repeat(64), "a".repeat(63)]) {
    const bad = { ...first, storage_key };
    assert.equal(writeDraft(bad, [fill], []), false);
    assert.equal(clearDraft(bad), false);
    assert.equal(readDraft(bad), null);
  }
  assert.equal(localStorage.length, 2);
  assert.ok(clearDraft(first));
  assert.equal(readDraft(first), null);
  assert.deepEqual(readDraft(other)?.deferred, ["paper"]);
  assert.ok(writeDraft(other, [], []));
  assert.equal(localStorage.length, 0);
});

test("corrupt, conflicting and oversized records cannot restore actions", () => {
  const current = review(row());
  assert.ok(writeDraft(current, [fill], []));
  const key = storageKey();
  const savedAt = Date.now();
  const base = { savedAt, deferred: [], rejected: [], queue: [fill] };
  const signed = { ...fill, signature: signatures.volume };
  for (const raw of [
    "{",
    "null",
    "[]",
    JSON.stringify(base),
    JSON.stringify({ ...base, queue: [signed], deferred: [true] }),
    JSON.stringify({
      ...base,
      queue: [signed],
      rejected: [{ ...rejection, field: "volume", signature: signatures.volume }],
    }),
    JSON.stringify({ ...base, queue: [signed], savedAt: savedAt + 60000 }),
    JSON.stringify({ ...base, queue: [signed], deferred: ["x".repeat(256 * 1024)] }),
  ]) {
    localStorage.setItem(key, raw);
    assert.equal(readDraft(current), null);
  }
  const keyTooLong = "x".repeat(256 * 1024);
  assert.equal(writeDraft(review(row({ key: keyTooLong })), [], [keyTooLong]), false);
});

test("only the eight most recent drafts remain and expired choices are never offered", (t) => {
  let now = Date.now();
  t.mock.method(Date, "now", () => now);
  localStorage.setItem("unrelated", "kept");
  const scopes = Array.from({ length: 10 }, (_, i) => ({
    ...review(row()),
    storage_key: String(i).repeat(64),
  }));
  for (const scope of scopes) {
    assert.ok(writeDraft(scope, [fill], []));
    now++;
  }
  for (const [i, scope] of scopes.entries()) assert.equal(!!readDraft(scope), i >= 2);
  now += 30 * 24 * 60 * 60 * 1000;
  for (const scope of scopes) assert.equal(readDraft(scope), null);
  assert.ok(writeDraft(review(row()), [fill], []));
  assert.equal(localStorage.length, 2);
  assert.equal(localStorage.getItem("unrelated"), "kept");
});

test("blocked storage and quota failures do not interrupt review", () => {
  const current = review(row());
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      setItem() {
        throw new DOMException("Full", "QuotaExceededError");
      },
    },
  });
  assert.equal(writeDraft(current, [fill], []), false);
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    get() {
      throw new DOMException("Disabled", "SecurityError");
    },
  });
  assert.equal(readDraft(current), null);
  assert.equal(writeDraft(current, [fill], []), false);
  assert.equal(clearDraft(current), false);
});
