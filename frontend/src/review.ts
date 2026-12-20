/** Pure view projections for entry filters, navigation and the unsaved fill list. */
import type { Command, Entry, Proposal, Restore, Target } from "./api.ts";

/** A fill keeps the exact source selected when it was added. */
export interface Fill {
  entry_key: string;
  field: string;
  source: string;
}

/**
 * Pause detail reads while an edit may have advanced the server ahead of its receipt.
 * Previews have no fixed revision. A completed review always requires its exact revision.
 */
export function detailRequest(
  key: string | undefined,
  finalRevision: string | undefined,
  busy: boolean,
  duplicate = false,
) {
  if (busy || duplicate || !key) return;
  return {
    key,
    accepts: (revision: string) => finalRevision === undefined || revision === finalRevision,
  };
}

/** Count references in each category independently of the active filter. */
export const filters = {
  All: () => true,
  "Needs attention": (e: Entry) => e.attention || e.duplicate || e.failed || e.errors > 0,
  Errors: (e: Entry) => e.duplicate || e.failed || e.errors > 0,
  Conflicts: (e: Entry) => e.fields_conflict.length + e.fields_different.length > 0,
  Fills: (e: Entry) => e.fields_updated.length > 0,
  Verified: (e: Entry) =>
    e.status === "confirmed" && !e.attention && !e.duplicate && !e.errors && !e.failed,
  Queued: (e: Entry, queued: Set<string>) => queued.has(e.key),
  Deferred: (e: Entry, _queued: Set<string>, deferred: Set<string>) => deferred.has(e.key),
};

/** The active facet can only be one of the labels shown above. */
export type Filter = keyof typeof filters;

/** Preserve source order. Every search term must occur in at least one indexed field. */
export function search(entries: Entry[], query: string) {
  const terms = query.trim().toLowerCase().split(/\s+/u);
  if (!terms[0]) return entries;
  return entries.filter((e) => {
    const text = [e.key, e.title, e.author, e.year, e.doi].join(" ").toLowerCase();
    return terms.every((term) => text.includes(term));
  });
}

/** Limit the library to a single page at a time. */
export const pageSize = 80;

/** Keep the page requested by the user until navigation or the last row on that page disappears. */
export function pageStart(requested: number, count: number) {
  const index = Math.max(0, Math.min(requested, count - 1));
  return Math.floor(index / pageSize) * pageSize;
}

/** Find the next unresolved item, wrapping once without leaving the active results. */
export function nextAttention(entries: Entry[], current: number) {
  for (let step = 1; step < entries.length; step++) {
    const index = (current + step) % entries.length;
    const entry = entries[index];
    if (entry && filters["Needs attention"](entry)) return index;
  }
  return -1;
}

/** Tuple encoding avoids collisions even for keys containing field names or separators. */
export function fieldId(key: string, field: string) {
  return JSON.stringify([key, field]);
}

/** Exclude existing values, manual choices, rejected/saved fields and already queued pairs. */
export function availableFills(
  entries: Entry[],
  selected: ReadonlyMap<string, Proposal>,
  queued: ReadonlySet<string>,
): Fill[] {
  const available: Fill[] = [];
  for (const entry of entries) {
    if (entry.duplicate) continue;
    for (const field of entry.automatic) {
      const id = fieldId(entry.key, field);
      const choice = selected.get(id);
      const source = entry.automatic_sources[field];
      if (
        !source ||
        entry.rejected.includes(field) ||
        queued.has(id) ||
        !entry.fields_updated.includes(field) ||
        entry.fields_conflict.includes(field) ||
        entry.fields_different.includes(field) ||
        (choice &&
          (!choice.automatic || !choice.selectable || choice.original || source !== choice.source))
      )
        continue;
      available.push({ entry_key: entry.key, field, source });
    }
  }
  return available;
}

/** Filter the eligible set by the complete result list, independent of paging or current row. */
export function queueScope(results: Entry[], eligible: Fill[], queued: Fill[]) {
  const visible = new Set(results.map((entry) => entry.key));
  return {
    available: eligible.filter((fill) => visible.has(fill.entry_key)),
    hidden: queued.filter((fill) => !visible.has(fill.entry_key)),
  };
}

/** Distinguish how many fields will change from how many references contain them. */
export function fieldCount(items: Target[]) {
  const keys = new Set(items.map((item) => item.entry_key));
  return `${items.length} field${items.length === 1 ? "" : "s"} in ${keys.size} reference${keys.size === 1 ? "" : "s"}`;
}

/** Derive undo targets from the accepted command, never from a possibly filtered list. */
export function undoFor(command: Exclude<Command, Restore>): Restore {
  if ("changes" in command) {
    return { restores: command.changes.map(({ entry_key, field }) => ({ entry_key, field })) };
  }
  const fields = "rejected_fields" in command ? command.rejected_fields : command.accepted_fields;
  return { restores: fields.map((field) => ({ entry_key: command.entry_key, field })) };
}

/** Only session changes and their known reversals can proceed without a file preview. */
export function needsPreview(command: Command, entries: Entry[]) {
  if ("rejected_fields" in command) return false;
  if (!("restores" in command)) return true;
  const rows = new Map(entries.map((entry) => [entry.key, entry]));
  return command.restores.some(
    ({ entry_key, field }) => !rows.get(entry_key)?.rejected.includes(field),
  );
}

/** A partial mutation receipt replaces only affected summary rows, preserving order and search context. */
export function mergeRows(entries: Entry[], changed: Entry[]) {
  const replacements = new Map(changed.map((entry) => [entry.key, entry]));
  return entries.map((entry) => replacements.get(entry.key) ?? entry);
}

/** Present the most actionable state on each compact library row. */
export function badge(entry: Entry) {
  if (entry.duplicate) return { label: "Duplicate", tone: "red" };
  if (entry.checking) return { label: "Checking", tone: "" };
  if (entry.failed) return { label: "Failed", tone: "red" };
  if (entry.errors)
    return { label: entry.errors === 1 ? "Error" : `${entry.errors} errors`, tone: "red" };
  if (filters.Conflicts(entry)) return { label: "Conflict", tone: "amber" };
  if (filters.Fills(entry)) return { label: "Fill", tone: "blue" };
  if (entry.attention) return { label: "Review", tone: "amber" };
  if (entry.saved_count) return { label: "Saved", tone: "teal" };
  if (filters.Verified(entry)) return { label: "Verified", tone: "teal" };
  return { label: entry.status === "skipped" ? "Skipped" : "Unchecked", tone: "" };
}
