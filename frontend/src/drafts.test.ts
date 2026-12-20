/** Exercise the browser storage boundary without giving the test access to a user's drafts. */
import assert from "node:assert/strict";
import test, { afterEach, beforeEach } from "node:test";
import type { Entry, Review } from "./api.ts";
import { DraftConflict, DraftSession, DraftUnavailable } from "./drafts.ts";

import type { Fill } from "./review.ts";

/** Open an independent tab over the current storage, as after an explicit reload. */
function readDraft(review: Review) {
  return new DraftSession(review).draft;
}

/** Record a fresh decision in a tab that just observed the current review. */
async function writeDraft(review: Review, queue: Fill[], deferred: string[]) {
  return (await new DraftSession(review).update(review, { queue, deferred })) === undefined;
}

/** Explicit discard of a draft that was just offered to the user. */
async function clearDraft(review: Review) {
  return (await new DraftSession(review).update(review)) === undefined;
}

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

test("only explicit identifiers and signatures survive a reload, in queue order", async (t) => {
  const savedAt = Date.now();
  t.mock.method(Date, "now", () => savedAt);
  const other = row({ key: "other" });
  const second = { ...fill, entry_key: other.key };
  const prior = review(row({ rejected: ["journal", "journal"], fields_conflict: [] }), other);
  const extra = { ...fill, value: "private volume", query: "search terms", payload: prior };
  assert.ok(await writeDraft(prior, [second, extra, fill], ["other", "missing", "other"]));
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

test("a fill still requires the same source, signature and pending automatic status", async () => {
  assert.ok(await writeDraft(review(row()), [fill], []));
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

test("only matching pending rejections are offered, never already rejected or saved fields", async () => {
  const prior = review(row({ rejected: ["journal"], fields_conflict: [] }));
  assert.ok(await writeDraft(prior, [], []));
  assert.equal(readDraft(prior), null);
  assert.equal(readDraft(review(row({ signatures: { ...signatures, journal: "changed" } }))), null);
  assert.equal(readDraft(review(row({ fields_conflict: [], saved_count: 1 }))), null);
  for (const group of ["fields_conflict", "fields_different", "fields_updated"]) {
    const pending = row({ fields_conflict: [], [group]: ["journal"] });
    assert.deepEqual(readDraft(review(pending))?.rejected, [rejection]);
  }
});

test("unknown and ambiguous keys drop out without losing independent choices", async () => {
  const other = row({ key: "other" });
  const prior = review(row({ rejected: ["journal"], fields_conflict: [] }), other);
  assert.ok(await writeDraft(prior, [fill], ["paper", "other"]));
  for (const current of [
    review(other),
    review(row({ duplicate: true }), other),
    review(row(), row(), other),
  ]) {
    assert.deepEqual(readDraft(current), { queue: [], rejected: [], deferred: ["other"] });
  }
});

test("incomplete and read-only snapshots cannot replace or resume choices", async () => {
  const done = review(row());
  assert.ok(await writeDraft(done, [fill], []));
  for (const current of [
    { ...done, progress: { ...done.progress, running: true } },
    { ...done, progress: { ...done.progress, completed: 0 } },
    { ...done, entries: [] },
    review(row({ checking: true })),
    { ...done, issues: ["Validation failed"] },
  ]) {
    assert.equal(readDraft(current), null);
    assert.equal(await writeDraft(current, [], []), false);
  }
  assert.deepEqual(readDraft(done)?.queue, [fill]);
});

test("scope, discard and empty drafts are isolated by the opaque server key", async () => {
  const first = review(row());
  const other = { ...first, storage_key: "2".repeat(64) };
  assert.ok(await writeDraft(first, [fill], []));
  assert.equal(readDraft(other), null);
  assert.ok(await writeDraft(other, [], ["paper"]));
  for (const storage_key of ["", first.file, "z".repeat(64), "a".repeat(63)]) {
    const bad = { ...first, storage_key };
    assert.equal(await writeDraft(bad, [fill], []), false);
    assert.equal(await clearDraft(bad), false);
    assert.equal(readDraft(bad), null);
  }
  assert.equal(localStorage.length, 2);
  assert.ok(await clearDraft(first));
  assert.equal(readDraft(first), null);
  assert.deepEqual(readDraft(other)?.deferred, ["paper"]);
  assert.ok(await writeDraft(other, [], []));
  assert.equal(localStorage.length, 0);
});

test("corrupt, conflicting and oversized records cannot restore actions", async () => {
  const current = review(row());
  assert.ok(await writeDraft(current, [fill], []));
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
  assert.equal(await writeDraft(review(row({ key: keyTooLong })), [], [keyTooLong]), false);
});

test("only the eight most recent drafts remain and expired choices are never offered", async (t) => {
  let now = Date.now();
  t.mock.method(Date, "now", () => now);
  localStorage.setItem("unrelated", "kept");
  const scopes = Array.from({ length: 10 }, (_, i) => ({
    ...review(row()),
    storage_key: String(i).repeat(64),
  }));
  for (const scope of scopes) {
    assert.ok(await writeDraft(scope, [fill], []));
    now++;
  }
  for (const [i, scope] of scopes.entries()) assert.equal(!!readDraft(scope), i >= 2);
  now += 30 * 24 * 60 * 60 * 1000;
  for (const scope of scopes) assert.equal(readDraft(scope), null);
  assert.ok(await writeDraft(review(row()), [fill], []));
  assert.equal(localStorage.length, 2);
  assert.equal(localStorage.getItem("unrelated"), "kept");
});

test("blocked storage and quota failures do not interrupt review", async () => {
  const current = review(row());
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    value: {
      setItem() {
        throw new DOMException("Full", "QuotaExceededError");
      },
    },
  });
  assert.equal(await writeDraft(current, [fill], []), false);
  Object.defineProperty(globalThis, "localStorage", {
    configurable: true,
    get() {
      throw new DOMException("Disabled", "SecurityError");
    },
  });
  assert.equal(readDraft(current), null);
  assert.equal(await writeDraft(current, [fill], []), false);
  assert.equal(await clearDraft(current), false);
});

test("competing snapshots cannot overwrite a decision or clear another tab's copy", async () => {
  const before = review(row());
  const first = new DraftSession(before);
  const second = new DraftSession(before);
  const queue = { queue: [fill], deferred: [] };
  const deferred = { queue: [], deferred: ["paper"] };
  const outcomes = await Promise.all([
    first.update(before, queue),
    second.update(before, deferred),
  ]);
  assert.equal(outcomes[0], undefined);
  assert.ok(outcomes[1] instanceof DraftConflict);
  assert.ok((await second.update(before)) instanceof DraftConflict);
  assert.deepEqual(readDraft(before)?.queue, [fill]);
  const stale = new DraftSession(before);
  assert.equal(await first.update(before), undefined);
  assert.ok((await stale.update(before, deferred)) instanceof DraftConflict);
  assert.equal(readDraft(before), null);
});

test("migration must preserve both another tab's old draft and any independent destination draft", async () => {
  const first = review(row());
  const other = { ...first, storage_key: "2".repeat(64) };
  const stale = new DraftSession(first);
  const owner = new DraftSession(first);
  const queue = { queue: [fill], deferred: [] };
  const deferred = { queue: [], deferred: ["paper"] };
  assert.equal(await owner.update(first, queue), undefined);
  assert.ok((await stale.update(other, deferred)) instanceof DraftConflict);
  assert.deepEqual(readDraft(first)?.queue, [fill]);
  assert.equal(readDraft(other), null);
  assert.ok(await writeDraft(other, [], ["paper"]));
  assert.ok((await owner.update(other, queue)) instanceof DraftConflict);
  assert.deepEqual(readDraft(first)?.queue, [fill]);
  assert.deepEqual(readDraft(other)?.deferred, ["paper"]);
  assert.ok(await clearDraft(other));
  assert.equal(await owner.update(other, deferred), undefined);
  assert.equal(readDraft(first), null);
  assert.deepEqual(readDraft(other)?.deferred, ["paper"]);
});

test("a migrated key invalidates tabs that first saw an empty draft, even after undo", async () => {
  const initial = review(row());
  const saved = { ...initial, storage_key: "2".repeat(64) };
  const independent = { ...initial, storage_key: "3".repeat(64) };
  const active = new DraftSession(initial);
  const stale = new DraftSession(initial);
  const separate = new DraftSession(independent);
  const empty = { queue: [], deferred: [] };
  const queued = { queue: [fill], deferred: [] };
  assert.equal(await active.update(initial, queued), undefined);
  assert.equal(await active.update(saved, empty), undefined);
  assert.ok(stale.changed());
  assert.ok((await stale.update(initial, queued)) instanceof DraftConflict);
  assert.equal(await separate.update(independent, queued), undefined);

  const beforeUndo = new DraftSession(saved);
  assert.equal(await active.update(initial, empty), undefined);
  assert.ok(beforeUndo.changed());
  assert.ok(stale.changed());
  assert.ok((await stale.update(initial)) instanceof DraftConflict);
  const reopened = new DraftSession(initial);
  assert.equal(reopened.changed(), false);
  assert.equal(await reopened.update(initial, queued), undefined);
  assert.deepEqual(readDraft(initial)?.queue, [fill]);
});

test("direct saves with no draft leave bounded migration history and invalidate old tabs", async () => {
  const initial = review(row());
  const stale = new DraftSession(initial);
  const active = new DraftSession(initial);
  for (let index = 2; index < 128; index++) {
    const next = { ...initial, storage_key: index.toString(16).padStart(64, "0") };
    assert.equal(await active.update(next, { queue: [], deferred: [] }), undefined);
  }
  assert.ok(stale.changed());
  assert.equal(active.changed(), false);
  assert.ok(localStorage.length <= 1);
  assert.ok((localStorage.getItem(storageKey())?.length ?? Infinity) <= 8192);
});

test("a queued decision during a pending server save cannot revive its source draft", async () => {
  const initial = review(row());
  const owner = new DraftSession(initial);
  const other = new DraftSession(initial);
  const after = { ...initial, revision: "saved", storage_key: "2".repeat(64) };
  let concurrent: ReturnType<DraftSession["update"]> | undefined;
  const saved = await owner.commit(
    async () => {
      concurrent = other.update(initial, { queue: [fill], deferred: [] });
      return after;
    },
    { queue: [], deferred: [] },
  );
  assert.ok(!(saved instanceof DraftConflict));
  assert.equal(saved.review, after);
  assert.equal(saved.error, undefined);
  assert.ok((await concurrent) instanceof DraftConflict);
  assert.equal(readDraft(initial), null);
  assert.equal(readDraft(after), null);
});

test("a same-key acknowledgement invalidates prior tabs and delayed reads without storing revisions", async () => {
  const initial = review(row());
  const owner = new DraftSession(initial);
  const other = new DraftSession(initial);
  const after = { ...initial, revision: "saved-despite-identical-file" };
  const empty = { queue: [], deferred: [] };
  const delayed = await DraftSession.load(async () => {
    const saved = await owner.commit(async () => after, empty);
    assert.ok(!(saved instanceof DraftConflict));
    assert.equal(saved.error, undefined);
    return initial;
  });
  assert.ok(other.changed());
  assert.ok(delayed.session.changed());
  assert.ok((await delayed.session.update(initial, empty)) instanceof DraftConflict);
  assert.equal(owner.changed(), false);
  assert.equal(new DraftSession(after).changed(), false);
  assert.ok(!JSON.stringify(localStorage).includes(after.revision));
});

test("a stale tab never submits and a failed request cannot run twice or clear the queue", async () => {
  const initial = review(row());
  const owner = new DraftSession(initial);
  const other = new DraftSession(initial);
  const choices = { queue: [fill], deferred: [] };
  let attempts = 0;
  const refused = async () => {
    attempts++;
    throw new Error("request refused");
  };
  assert.equal(await owner.update(initial, choices), undefined);
  assert.ok((await other.commit(refused, choices)) instanceof DraftConflict);
  assert.equal(attempts, 0);
  await assert.rejects(owner.commit(refused, choices), /request refused/);
  assert.equal(attempts, 1);
  assert.deepEqual(readDraft(initial)?.queue, [fill]);
  assert.equal(owner.changed(), false);
});

test("a preexisting target draft survives a server acknowledgement and the old tab is invalidated", async () => {
  const initial = review(row());
  const target = { ...initial, revision: "saved", storage_key: "2".repeat(64) };
  assert.ok(await writeDraft(target, [], ["paper"]));
  const owner = new DraftSession(initial);
  const other = new DraftSession(initial);
  const saved = await owner.commit(async () => target, { queue: [], deferred: [] });
  assert.ok(!(saved instanceof DraftConflict));
  assert.equal(saved.review, target);
  assert.ok(saved.error instanceof DraftConflict);
  assert.deepEqual(readDraft(target)?.deferred, ["paper"]);
  assert.ok(other.changed());
});

test("a missing Web Lock still permits one reviewed server request without replacing a draft", async () => {
  const initial = review(row());
  assert.ok(await writeDraft(initial, [fill], []));
  const owner = new DraftSession(initial);
  const previous = Object.getOwnPropertyDescriptor(navigator, "locks");
  let attempts = 0;
  Object.defineProperty(navigator, "locks", { configurable: true, value: undefined });
  try {
    const saved = await owner.commit(
      async () => {
        attempts++;
        return { ...initial, revision: "saved" };
      },
      { queue: [], deferred: [] },
    );
    assert.ok(!(saved instanceof DraftConflict));
    assert.equal(saved.review.revision, "saved");
    assert.ok(saved.error instanceof DraftUnavailable);
    assert.equal(attempts, 1);
    assert.deepEqual(readDraft(initial)?.queue, [fill]);
  } finally {
    if (previous) Object.defineProperty(navigator, "locks", previous);
    else Reflect.deleteProperty(navigator, "locks");
  }
});

for (const failure of ["missing lock", "denied lock", "blocked storage"]) {
  test(`discard with ${failure} keeps the saved rejection even if access returns`, async () => {
    const initial = review(row());
    assert.ok(await writeDraft(review(row({ rejected: ["journal"] })), [], []));
    const key = storageKey();
    const saved = localStorage.getItem(key);
    const session = new DraftSession(initial);
    assert.deepEqual(session.draft?.rejected, [rejection]);

    const storage = failure === "blocked storage";
    const target = storage ? globalThis : navigator;
    const property = storage ? "localStorage" : "locks";
    const previous = Object.getOwnPropertyDescriptor(target, property);
    const denied = () => {
      throw new DOMException("Disabled", "SecurityError");
    };
    const value = failure === "missing lock" ? undefined : { request: async () => denied() };
    Object.defineProperty(target, property, {
      configurable: true,
      ...(storage ? { get: denied } : { value }),
    });
    try {
      const discard = await session.update(initial);
      assert.ok(discard instanceof DraftUnavailable);
      assert.match(discard.message, /Could not clear the saved draft/);
    } finally {
      if (previous) Object.defineProperty(target, property, previous);
      else Reflect.deleteProperty(target, property);
    }

    const choices = { queue: [fill], deferred: ["paper"] };
    assert.ok((await session.update(initial, choices)) instanceof DraftUnavailable);
    const after = { ...initial, storage_key: "2".repeat(64) };
    const other = new DraftSession(initial);
    for (const next of [after, initial]) {
      const result = await session.commit(async () => next, choices);
      assert.ok(!(result instanceof DraftConflict));
      assert.ok(result.error instanceof DraftUnavailable);
      assert.match(result.error.message, /this tab/);
      assert.equal(localStorage.getItem(key), saved);
      assert.equal(readDraft(after), null);
    }
    assert.ok(other.changed());
    assert.ok((await session.update(initial)) instanceof DraftUnavailable);
    assert.equal(localStorage.getItem(key), saved);
  });
}

test("a newer draft still blocks discard without Web Locks", async () => {
  const initial = review(row());
  assert.ok(await writeDraft(initial, [fill], []));
  const stale = new DraftSession(initial);
  assert.ok(await writeDraft(initial, [], ["paper"]));
  const previous = Object.getOwnPropertyDescriptor(navigator, "locks");
  Object.defineProperty(navigator, "locks", { configurable: true, value: undefined });
  try {
    assert.ok((await stale.update(initial)) instanceof DraftConflict);
    assert.deepEqual(readDraft(initial)?.deferred, ["paper"]);
  } finally {
    if (previous) Object.defineProperty(navigator, "locks", previous);
    else Reflect.deleteProperty(navigator, "locks");
  }
});
