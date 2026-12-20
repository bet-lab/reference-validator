/** Browser-local choices only. A draft never authorizes or submits a server edit. */
import * as v from "valibot";
import type { Entry, Review } from "./api.ts";
import { availableFills, type Fill, fieldId } from "./review.ts";

const prefix = "reference-validator:draft:v1:";
const opaqueKey = /^[0-9a-f]{64}$/i;
const lifetime = 30 * 24 * 60 * 60 * 1000;
const maxDrafts = 8;
const maxLength = 256 * 1024; // UTF-16 code units per snapshot.
const historyKey = `${prefix}migrations`;
const historyLimit = 64;
const history = v.strictObject({
  sequence: v.pipe(v.number(), v.safeInteger(), v.minValue(0)),
  sources: v.pipe(v.array(v.pipe(v.string(), v.regex(opaqueKey))), v.maxLength(historyLimit)),
});
type History = v.InferOutput<typeof history>;

/** Track acknowledged revisions by source key, including saves with identical destination bytes. */
function historyOfChanges(): History {
  const raw = localStorage.getItem(historyKey);
  if (raw && raw.length <= 8192) {
    try {
      const parsed = v.safeParse(history, JSON.parse(raw), { abortEarly: true });
      if (parsed.success) return parsed.output;
    } catch {
      // Invalid metadata cannot authorize a write or prevent reading an independent draft.
    }
  }
  return { sequence: 0, sources: [] };
}

const name = v.pipe(v.string(), v.nonEmpty());
const choice = { entry_key: name, field: name, signature: name };
const snapshot = v.strictObject({
  savedAt: v.pipe(v.number(), v.integer()),
  queue: v.array(v.strictObject({ ...choice, source: name })),
  rejected: v.array(v.strictObject(choice)),
  deferred: v.array(name),
});
type Snapshot = v.InferOutput<typeof snapshot>;

export type Draft = {
  queue: Fill[];
  rejected: Snapshot["rejected"];
  deferred: string[];
};

/** Never replace a complete draft with a preview or a read-only pass. */
function complete(review: Review) {
  const { running, completed, total } = review.progress;
  return (
    opaqueKey.test(review.storage_key) &&
    !running &&
    completed === total &&
    total === review.entries.length &&
    !review.issues.length &&
    !review.entries.some((entry) => entry.checking)
  );
}

function uniqueRows(entries: Entry[]) {
  const rows = new Map<string, Entry>();
  const seen = new Set<string>();
  for (const entry of entries) {
    if (!entry.key || entry.duplicate || seen.has(entry.key)) rows.delete(entry.key);
    else rows.set(entry.key, entry);
    seen.add(entry.key);
  }
  return rows;
}

/** Use the same eligibility checks as Queue all, preserving the user's queue order. */
function signedQueue(rows: Map<string, Entry>, queue: readonly Fill[]): Snapshot["queue"] {
  if (!queue.length) return [];
  const available = availableFills([...rows.values()], new Map(), new Set());
  const sources = new Map(
    available.map((fill) => [fieldId(fill.entry_key, fill.field), fill.source]),
  );
  const result: Snapshot["queue"] = [];
  for (const { entry_key, field, source } of queue) {
    const id = fieldId(entry_key, field);
    const signature = rows.get(entry_key)?.signatures[field];
    if (
      !field ||
      !source ||
      typeof signature !== "string" ||
      !signature ||
      sources.get(id) !== source
    )
      continue;
    result.push({ entry_key, field, source, signature });
    sources.delete(id);
  }
  return result;
}

function deferredKeys(rows: Map<string, Entry>, keys: readonly string[]) {
  return [...new Set(keys)].filter((key) => rows.has(key));
}

function stored(raw: string | null): Snapshot | null {
  if (!raw || raw.length > maxLength) return null;
  try {
    const parsed = v.safeParse(snapshot, JSON.parse(raw), { abortEarly: true });
    if (!parsed.success) return null;
    const age = Date.now() - parsed.output.savedAt;
    return age >= 0 && age < lifetime ? parsed.output : null;
  } catch {
    return null;
  }
}

/** Recheck each decision independently. Reading never changes the server or the draft. */
function readDraft(review: Review, raw: string | null): Draft | null {
  if (!complete(review)) return null;
  const draft = stored(raw);
  if (!draft) return null;
  const rows = uniqueRows(review.entries);
  const pending = new Map<string, Draft["rejected"][number]>();
  for (const item of draft.rejected) {
    const { entry_key, field, signature } = item;
    const row = rows.get(entry_key);
    if (
      row &&
      !row.rejected.includes(field) &&
      row.signatures[field] === signature &&
      (row.fields_updated.includes(field) ||
        row.fields_conflict.includes(field) ||
        row.fields_different.includes(field))
    )
      pending.set(fieldId(entry_key, field), item);
  }

  const matching = draft.queue.filter(
    ({ entry_key, field, signature }) => rows.get(entry_key)?.signatures[field] === signature,
  );
  const queue: Fill[] = [];
  for (const { entry_key, field, source } of signedQueue(rows, matching)) {
    // A corrupted draft may claim both decisions for one field. Offer neither.
    if (!pending.delete(fieldId(entry_key, field))) queue.push({ entry_key, field, source });
  }
  const rejected = [...pending.values()];
  const deferred = deferredKeys(rows, draft.deferred);
  return queue.length || rejected.length || deferred.length ? { queue, rejected, deferred } : null;
}

/** Keep only recent drafts belonging to this version, leaving other origin data alone. */
function prune(current: string) {
  const others: { key: string; savedAt: number }[] = [];
  // Removing keys can change the browser's enumeration order. Collect them first.
  const discard: string[] = [];
  for (let i = 0; i < localStorage.length; i++) {
    const key = localStorage.key(i);
    if (!key?.startsWith(prefix) || key === current || !opaqueKey.test(key.slice(prefix.length)))
      continue;
    const item = stored(localStorage.getItem(key));
    if (item) others.push({ key, savedAt: item.savedAt });
    else discard.push(key);
  }
  others.sort((a, b) => b.savedAt - a.savedAt);
  for (const { key } of others.slice(maxDrafts - 1)) discard.push(key);
  for (const key of discard) localStorage.removeItem(key);
}

/** The displayed decisions. Server rejections are always derived from the current review. */
type Decisions = { queue: readonly Fill[]; deferred: readonly string[] };

/** Encode only citekeys, field/source identifiers, fingerprints and a timestamp. */
function encode(review: Review, decisions: Decisions): string | null {
  const rows = uniqueRows(review.entries);
  const rejected: Draft["rejected"] = [];
  for (const row of rows.values()) {
    for (const field of new Set(row.rejected)) {
      const signature = row.signatures[field];
      if (field && typeof signature === "string" && signature)
        rejected.push({ entry_key: row.key, field, signature });
    }
  }
  const queue = signedQueue(rows, decisions.queue);
  const deferred = deferredKeys(rows, decisions.deferred);
  if (!queue.length && !rejected.length && !deferred.length) return null;
  return JSON.stringify({ savedAt: Date.now(), queue, rejected, deferred });
}

/** Refusing to overwrite a newer draft requires the user to reload it. */
export class DraftConflict {
  readonly message =
    "The browser draft changed in another tab. Reload to review the saved draft. This tab’s unsaved choices will be lost.";
}

/** Storage and quota failures leave the active review usable in memory. */
export class DraftUnavailable {
  readonly message: string;

  constructor(retained = false) {
    this.message = retained
      ? "Could not clear the saved draft. It remains in this browser. You can continue in this tab, but new draft choices won’t be saved."
      : "Could not update the draft in this browser. Keep this tab open.";
  }
}

/**
 * One lock covers the final check, any server request and the corresponding draft update.
 * If acquiring the lock fails, allow in-memory work only. Never retry a started operation.
 */
async function serialized<T>(operation: (locked: boolean) => Promise<T>) {
  let started = false;
  try {
    return await navigator.locks.request(prefix, () => {
      started = true;
      return operation(true);
    });
  } catch (error) {
    if (started) throw error;
    return operation(false);
  }
}

/** Track the exact draft observed at load and each successful write in this tab. */
export class DraftSession {
  #key: string;
  #expected: string | null | undefined;
  #retained?: { key: string; raw: string };
  #sequence = 0;
  readonly draft: Draft | null;

  /** Read and validate the very same bytes that will guard subsequent updates and discard. */
  constructor(review: Review) {
    this.#key = prefix + review.storage_key;
    this.draft = null;
    if (!opaqueKey.test(review.storage_key)) return;
    try {
      this.#sequence = historyOfChanges().sequence;
      this.#expected = localStorage.getItem(this.#key);
      this.draft = readDraft(review, this.#expected);
    } catch {
      // An unreadable key must never be treated as an empty draft.
      this.#expected = undefined;
    }
  }

  /** Remember the start of a list request so late responses cannot adopt a later edit's history. */
  static async load(read: () => Promise<Review>) {
    let sequence: number | undefined;
    try {
      sequence = historyOfChanges().sequence;
    } catch {
      // A blocked browser store does not prevent a read-only snapshot or in-memory edits.
    }
    const review = await read();
    const session = new DraftSession(review);
    if (sequence !== undefined) session.#sequence = sequence;
    return { review, session };
  }

  /** A tab older than the bounded history must reload instead of guessing which keys moved. */
  #stale({ sequence, sources }: History) {
    const count = sequence - this.#sequence;
    return (
      count < 0 ||
      count > sources.length ||
      sources.slice(0, count).includes(this.#key.slice(prefix.length)) ||
      localStorage.getItem(this.#key) !== this.#expected
    );
  }

  /** Detect stale decisions before submitting an irreversible server action. */
  changed(): boolean {
    try {
      return this.#expected !== undefined && this.#stale(historyOfChanges());
    } catch {
      return false;
    }
  }

  /**
   * Refuse stale requests before submitting. After acknowledgement, return the updated review
   * even if draft persistence fails, so the caller never offers to repeat a completed write.
   */
  async commit(submit: () => Promise<Review>, decisions: Decisions) {
    return serialized(async (locked) => {
      if (this.changed()) return new DraftConflict();
      const review = await submit();
      const error = this.#publish(review, decisions, locked, true);
      return { review, error };
    });
  }

  /** Serialize a browser-only change or explicit discard with pending server actions. */
  async update(review: Review, decisions?: Decisions) {
    return serialized(async (locked) => this.#publish(review, decisions, locked));
  }

  /** After a failed discard, keep this session in memory even if storage access returns. */
  #publish(
    review: Review,
    decisions: Decisions | undefined,
    locked: boolean,
    acknowledged = false,
  ) {
    const key = prefix + review.storage_key;
    const moving = key !== this.#key;
    // Undo can return to the original key. Only the exact copy left behind is expected there.
    const destination = this.#retained?.key === key ? this.#retained.raw : null;
    const unavailable = () => {
      if (!decisions && this.#expected && !this.#retained)
        this.#retained = { key: this.#key, raw: this.#expected };
      if (this.#retained && acknowledged && moving) {
        this.#key = key;
        this.#expected = destination;
      }
      return new DraftUnavailable(!!this.#retained);
    };
    if (!locked) return this.changed() ? new DraftConflict() : unavailable();
    if (
      this.#expected === undefined ||
      !opaqueKey.test(review.storage_key) ||
      (decisions && !complete(review))
    )
      return unavailable();
    try {
      const recent = historyOfChanges();
      const conflict = this.#stale(recent) || (moving && localStorage.getItem(key) !== destination);
      if (acknowledged || (moving && !conflict)) {
        // A server change invalidates other tabs even when no draft can be migrated.
        recent.sequence++;
        recent.sources = [this.#key.slice(prefix.length), ...recent.sources].slice(0, historyLimit);
        localStorage.setItem(historyKey, JSON.stringify(recent));
      }
      if (conflict) return new DraftConflict();
      this.#sequence = recent.sequence;
      if (this.#retained) return unavailable();
      const raw = decisions ? encode(review, decisions) : null;
      if (raw === null) localStorage.removeItem(key);
      else {
        if (raw.length > maxLength) return new DraftUnavailable();
        localStorage.setItem(key, raw);
      }
      if (moving) localStorage.removeItem(this.#key);
      this.#key = key;
      this.#expected = raw;
      if (raw !== null) prune(key);
      return undefined;
    } catch {
      return unavailable();
    }
  }
}
