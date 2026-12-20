/** Pure submission readiness projection. A check that could not run is never reported as passed. */
import type { Entry, Review } from "./api.ts";

/** Ordered from most to least urgent. */
export type Severity = "block" | "review" | "unchecked" | "pass";

/** One finding. Items without an entry, such as undefined citekeys, are not selectable. */
export interface Item {
  key: string;
  note: string;
  entry?: Entry;
}

/** A single check with its outcome, the reason it matters and what to do next. */
export interface Check {
  id: string;
  severity: Severity;
  title: string;
  summary: string;
  guidance: string;
  items: Item[];
}

/** The overall answer shown first, derived from the checks below it. */
export interface Verdict {
  tone: Severity | "running";
  title: string;
  text: string;
}

export interface Preflight {
  checks: Check[];
  counts: Record<Severity, number>;
  verdict: Verdict;
}

export const severities: Severity[] = ["block", "review", "unchecked", "pass"];

export const groupTitles: Record<Severity, string> = {
  block: "Must fix",
  review: "Review",
  unchecked: "Not checked",
  pass: "Passed",
};

/** Count with the matching noun, e.g. "1 entry" or "3 entries". */
export function plural(count: number, one: string, many = `${one}s`) {
  return `${count} ${count === 1 ? one : many}`;
}

function join(...parts: (string | false | undefined)[]) {
  return parts.filter(Boolean).join(" · ");
}

function located(entry: Entry, note = ""): Item {
  return { key: entry.key, entry, note: join(entry.line !== null && `line ${entry.line}`, note) };
}

/** The server counts a repeated citekey as one of the entry's errors. */
export function ownErrors(entry: Entry) {
  return Math.max(0, entry.errors - (entry.duplicate ? 1 : 0));
}

/** Pending field decisions, grouped by kind, for one compact note. */
function proposalNote(entry: Entry) {
  const groups: [string, string[]][] = [
    ["Conflict", entry.fields_conflict],
    ["Different", entry.fields_different],
    ["Fill", entry.fields_updated],
  ];
  return join(
    ...groups.map(([name, fields]) => fields.length > 0 && `${name}: ${fields.join(", ")}`),
  );
}

/** Prefer the first declaration so a selection opens the same row the library lists first. */
function byKey(entries: Entry[]) {
  const map = new Map<string, Entry>();
  for (const entry of entries) if (!map.has(entry.key)) map.set(entry.key, entry);
  return map;
}

/** Build every check for one snapshot. Running reviews still list the findings available so far. */
export function preflight(review: Review): Preflight {
  const entries = review.entries;
  const total = entries.length;
  const running = review.progress.running;
  const checks: Check[] = [];
  const add = (check: Check) => checks.push(check);
  /** Report a finding when there are items, otherwise a pass only if the check actually ran. */
  function check(
    id: string,
    severity: Severity,
    title: string,
    items: Item[],
    found: string,
    guidance: string,
    passed?: string,
  ) {
    if (items.length) add({ id, severity, title, summary: found, guidance, items });
    else if (passed) add({ id, severity: "pass", title, summary: passed, guidance: "", items: [] });
  }

  const checking = entries.filter((e) => e.checking);
  if (running) {
    add({
      id: "running",
      severity: "unchecked",
      title: "Still checking",
      summary: `${review.progress.completed} of ${plural(review.progress.total, "entry", "entries")} checked.`,
      guidance: "Wait for validation to finish. Findings below can still change.",
      items: checking.map((e) => located(e, "Checking")),
    });
  }

  if (!total && !running) {
    add({
      id: "empty",
      severity: "block",
      title: "No references",
      summary: "The bibliography has no entries to check.",
      guidance: "Check that the validator was started with the manuscript's .bib file.",
      items: [],
    });
  }

  const failed = entries.filter((e) => e.failed);
  const lookedUp = !review.offline && entries.some((e) => !e.checking && e.status !== "skipped");
  const duplicates = entries.filter((e) => e.duplicate);
  // The server also states these findings as editing locks. Report each once, in its own check.
  const issues = review.issues.filter((issue) => {
    if (
      duplicates.length &&
      (issue.startsWith("Duplicate citekeys:") ||
        /^line \d+, column \d+: duplicate citekey /u.test(issue))
    )
      return false;
    if (
      review.citations?.error &&
      issue.startsWith("Check manuscript citations and reopen review.")
    )
      return false;
    if (
      failed.length &&
      (issue === "Retry failed checks before editing." ||
        issue === "Validation is incomplete. Check failed entries before editing.")
    )
      return false;
    return true;
  });
  check(
    "issues",
    "block",
    "Review issues",
    issues.map((note) => ({ key: "", note })),
    `${plural(issues.length, "issue")} stopped this review from completing.`,
    "Resolve the issue, then restart the validator to run a complete review.",
  );

  check(
    "failed",
    "block",
    "Failed lookups",
    failed.map((e) => located(e, "Provider lookup failed")),
    `${plural(failed.length, "entry", "entries")} could not be checked against metadata providers.`,
    "Retry when the providers are reachable. A failed lookup leaves the entry unverified.",
    lookedUp && !running ? "Every metadata lookup that ran completed." : undefined,
  );

  const duplicateKeys = new Set(duplicates.map((e) => e.key));
  check(
    "duplicates",
    "block",
    "Duplicate citekeys",
    duplicates.map((e) => located(e, "Declared more than once")),
    `${plural(duplicateKeys.size, "citekey")} ${duplicateKeys.size === 1 ? "is" : "are"} declared ${duplicates.length} times in total.`,
    "Compare every field. For the same work, merge fields found in only one declaration before deleting the rest. Otherwise give each a unique key and update its citations.",
    total ? "Every citekey is declared once." : undefined,
  );

  const errors = entries.filter((e) => ownErrors(e) > 0);
  check(
    "errors",
    "block",
    "Required fields and errors",
    errors.map((e) => located(e, plural(ownErrors(e), "error"))),
    `${plural(errors.length, "entry", "entries")} ${errors.length === 1 ? "has" : "have"} missing required fields or other errors.`,
    "Open each entry to see which field is missing or malformed, then correct it in the .bib file.",
    total ? "No entry has missing required fields or errors." : undefined,
  );

  const invalid = entries.filter((e) => e.invalid_doi);
  check(
    "invalid-doi",
    "block",
    "Invalid DOIs",
    invalid.map((e) => located(e, e.doi)),
    `${plural(invalid.length, "DOI")} ${invalid.length === 1 ? "is" : "are"} not valid.`,
    "Copy the DOI from the publisher's page. Remove any URL prefix or trailing punctuation.",
    total ? "No DOI was flagged as invalid." : undefined,
  );

  const citations = review.citations;
  const known = byKey(entries);
  if (citations === null) {
    add({
      id: "citations",
      severity: "unchecked",
      title: "Manuscript citations",
      summary: "No citation file was supplied.",
      guidance:
        "Compile the manuscript, then restart the validator with --citations and its .aux or .bcf file.",
      items: [],
    });
  } else if (citations.error) {
    // Read and parse errors discard all keys. Alias ambiguity preserves the parsed keys.
    const ambiguous = citations.keys.length > 0;
    add({
      id: "citations",
      severity: "block",
      title: ambiguous ? "Ambiguous citation aliases" : "Citation file not read",
      summary: citations.error,
      guidance: ambiguous
        ? `Check the ids fields in the .bib file, then restart the validator with the recompiled ${citations.file}.`
        : `Check ${citations.file}, recompile the manuscript if needed and restart the validator.`,
      items: [],
    });
  }
  if (citations) {
    check(
      "undefined",
      "block",
      "Cited but not in the bibliography",
      citations.undefined.map((key) => ({ key, note: "No matching entry" })),
      `${plural(citations.undefined.length, "citekey")} in ${citations.file} ${citations.undefined.length === 1 ? "has" : "have"} no match in this bibliography.`,
      "Check the other .bib files used by the manuscript, then add each missing entry or correct its citekey where needed.",
      citations.error
        ? undefined
        : `Every citekey recorded in ${citations.file} resolves to this bibliography.`,
    );
  }
  if (citations && !citations.error) {
    if (citations.wildcard) {
      add({
        id: "unused",
        severity: "unchecked",
        title: "Citation coverage",
        summary: `${citations.file} contains a wildcard that includes every entry.`,
        guidance:
          "To check which entries are cited explicitly, compile without the wildcard and review the resulting citation file.",
        items: [],
      });
    } else {
      check(
        "unused",
        "review",
        "Not found in this citation file",
        citations.unused.map((key) => {
          const entry = known.get(key);
          const note = "Not found in this citation file";
          return entry ? located(entry, note) : { key, note };
        }),
        `${plural(citations.unused.length, "entry", "entries")} in this bibliography ${citations.unused.length === 1 ? "is" : "are"} absent from ${citations.file}.`,
        "Before removing an entry, check any child .aux files and other documents that use this bibliography.",
        `Every entry in this bibliography is cited in ${citations.file}.`,
      );
    }
    // Biblatex resolves an ids alias to its entry, so it is neither a key nor undefined.
    const undefinedKeys = new Set(citations.undefined);
    const aliases = citations.keys.filter((key) => !known.has(key) && !undefinedKeys.has(key));
    if (aliases.length) {
      add({
        id: "aliases",
        severity: "pass",
        title: "Cited through aliases",
        summary: `${plural(aliases.length, "citekey")} in ${citations.file} matched an entry's ids field.`,
        guidance: "",
        items: aliases.map((key) => ({ key, note: "Alias" })),
      });
    }
  }

  const proposals = entries.filter((e) => proposalNote(e));
  const rejected = entries.reduce((sum, e) => sum + e.rejected.length, 0);
  check(
    "proposals",
    "review",
    "Unresolved proposals",
    proposals.map((e) => located(e, proposalNote(e))),
    `${plural(proposals.length, "entry", "entries")} ${proposals.length === 1 ? "has" : "have"} proposed changes without a decision.` +
      (rejected
        ? ` ${plural(rejected, "rejected field")} ${rejected === 1 ? "is" : "are"} not counted.`
        : ""),
    "Save or reject each proposal so the bibliography reflects your choice.",
    lookedUp && !running ? "Every proposal has a decision." : undefined,
  );

  const unconfirmed = entries.filter(
    (e) => !e.failed && !e.checking && !["confirmed", "skipped"].includes(e.status),
  );
  const allMatched =
    !review.offline &&
    !running &&
    review.progress.completed === review.progress.total &&
    total > 0 &&
    entries.every((e) => !e.failed && !e.checking && e.status === "confirmed");
  check(
    "unconfirmed",
    "review",
    "Unconfirmed matches",
    unconfirmed.map((e) =>
      located(e, e.status === "mismatch" ? "Provider disagrees" : "Not confirmed"),
    ),
    `${plural(unconfirmed.length, "entry", "entries")} could not be matched to a published record.`,
    "Check the title, authors, year and DOI against the publication.",
    allMatched ? "Every entry matched a published record." : undefined,
  );

  const warnings = entries.filter((e) => e.warnings > 0);
  check(
    "warnings",
    "review",
    "Warnings",
    warnings.map((e) => located(e, plural(e.warnings, "warning"))),
    `${plural(warnings.length, "entry", "entries")} ${warnings.length === 1 ? "has" : "have"} formatting or consistency warnings.`,
    "Open each entry to read the warning and decide whether the journal style requires a change.",
    total ? "No entry has warnings." : undefined,
  );

  const missingDoi = entries.filter((e) => !e.doi.trim());
  check(
    "missing-doi",
    "review",
    "Missing DOIs",
    missingDoi.map((e) => located(e, e.title || "Untitled reference")),
    `${plural(missingDoi.length, "entry", "entries")} ${missingDoi.length === 1 ? "has" : "have"} no DOI.`,
    "Add the DOI where the publisher assigned one. Books, reports and web pages may not have one.",
    total ? "Every entry has a DOI." : undefined,
  );

  const skipped = entries.filter((e) => e.status === "skipped");
  if (skipped.length) {
    const all = skipped.length === total;
    add({
      id: "skipped",
      severity: "unchecked",
      title: "Metadata lookups skipped",
      summary: all
        ? `No entry was compared with published metadata${review.offline ? " because this review is offline" : ""}.`
        : `${plural(skipped.length, "entry", "entries")} ${skipped.length === 1 ? "was" : "were"} not compared with published metadata.`,
      guidance: review.offline
        ? "Restart the validator without --offline to confirm titles, authors, years and DOIs."
        : "These entries lack enough metadata to look up. Add a DOI or title to check them.",
      items: all ? [] : skipped.map((e) => located(e, "Lookup skipped")),
    });
  }

  checks.sort((a, b) => severities.indexOf(a.severity) - severities.indexOf(b.severity));
  const counts = { block: 0, review: 0, unchecked: 0, pass: 0 };
  for (const item of checks) counts[item.severity]++;
  return { checks, counts, verdict: verdict(review, counts) };
}

/** Lead with the strongest outcome. "Ready" requires every check, including citations, to pass. */
function verdict(review: Review, counts: Record<Severity, number>): Verdict {
  const { block, review: pending, unchecked } = counts;
  const rest = join(
    pending > 0 && `${plural(pending, "check")} to review`,
    unchecked > 0 && `${plural(unchecked, "check")} not run`,
  );
  if (review.progress.running)
    return {
      tone: "running",
      title: "Validation in progress",
      text: `${review.progress.completed} of ${review.progress.total} checked. Findings can still change.`,
    };
  if (block)
    return {
      tone: "block",
      title: "Not ready to submit",
      text: `${join(`${plural(block, "check")} must be fixed`, rest)}.`,
    };
  if (pending) return { tone: "review", title: "Review before submitting", text: `${rest}.` };
  if (unchecked)
    return {
      tone: "unchecked",
      title: "No problems in the checks that ran",
      text: `${plural(unchecked, "check")} could not run, so the bibliography is not fully cleared.`,
    };
  return {
    tone: "pass",
    title: "Ready to submit",
    text: `All ${plural(review.entries.length, "entry", "entries")} passed every check.`,
  };
}
