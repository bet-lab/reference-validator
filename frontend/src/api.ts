/** Parse only the fields the UI consumes. Provider and bibliography text stay plain strings. */
import * as v from "valibot";

const count = v.pipe(v.number(), v.integer(), v.minValue(0));
const name = v.pipe(v.string(), v.nonEmpty());
const strings = v.array(v.string());
const values = v.record(v.string(), v.string());
const progress = v.object({ running: v.boolean(), completed: count, total: count });
const heading = {
  line: v.nullable(count),
  title: v.string(),
  author: v.string(),
  year: v.string(),
  status: name,
  checking: v.boolean(),
};
const summary = v.object({
  ...heading,
  key: v.string(),
  doi: v.string(),
  failed: v.boolean(),
  duplicate: v.boolean(),
  rejected: strings,
  signatures: values,
  invalid_doi: v.boolean(),
  attention: v.boolean(),
  errors: count,
  warnings: count,
  saved_count: count,
  fields_conflict: strings,
  fields_different: strings,
  fields_updated: strings,
  automatic: strings,
  automatic_sources: values,
});
const proposal = v.object({
  original: v.string(),
  value: v.string(),
  reason: v.string(),
  source: v.string(),
  automatic: v.boolean(),
  selectable: v.boolean(),
});
const lint = v.object({
  level: v.string(),
  code: v.string(),
  message: v.string(),
  field: v.nullable(v.string()),
});

/** Response contracts for a single in-memory review. Validate before changing the displayed revision. */
export const responses = {
  progress,
  entries: v.object({
    progress,
    entries: v.array(summary),
    issues: strings,
    offline: v.boolean(),
    retryable: v.optional(v.boolean()),
    file: v.string(),
    destination: name,
    in_place: v.boolean(),
    storage_key: v.string(),
    citations: v.nullable(
      v.object({
        file: v.string(),
        undefined: strings,
        unused: strings,
        wildcard: v.boolean(),
        error: v.string(),
        keys: strings,
      }),
    ),
    revision: name,
  }),
  entry: v.object({
    ...heading,
    fields_conflict: v.record(v.string(), values),
    fields_different: v.record(v.string(), values),
    entry_key: v.string(),
    revision: name,
    reason: v.string(),
    proposals: v.record(v.string(), v.pipe(v.array(proposal), v.nonEmpty())),
    applied: values,
    rejected: strings,
    fields_identical: values,
    fields_not_in_api: values,
    field_sources: values,
    evidence: v.record(v.string(), v.object({ status: name, reason: v.string() })),
    all_sources_data: v.record(v.string(), values),
    messages: strings,
    lint_messages: v.array(lint),
  }),
  mutation: v.object({
    success: v.literal(true),
    revision: name,
    storage_key: v.string(),
    changed: v.array(summary),
  }),
  preview: v.object({ revision: name, diff: v.string() }),
};

/** One complete or still-running pass over the bibliography. */
export type Review = v.InferOutput<typeof responses.entries>;
/** Source-order row and server-approved list of automatic fills. */
export type Entry = v.InferOutput<typeof summary>;
/** Per-entry evidence, immutable originals and latest accepted values. */
export type Detail = v.InferOutput<typeof responses.entry>;
/** One source's offer for a particular field. */
export type Proposal = v.InferOutput<typeof proposal>;
/** The server addresses a field by its unique citekey and field name. */
export type Target = { entry_key: string; field: string };
/** A single atomic restore may cover a whole prior batch. */
export type Restore = { restores: Target[] };

/** Only explicit commands are posted. Rejecting fields changes the review session only. */
export type Command =
  | { changes: { entry_key: string; field: string; source: string }[] }
  | { entry_key: string; accepted_fields: [string]; selected_sources: Record<string, string> }
  | { entry_key: string; rejected_fields: string[] }
  | Restore;

/** Request local review data once. Abort old reads and never follow redirects or replay writes. */
async function request<T>(
  path: string,
  schema: v.GenericSchema<unknown, T>,
  signal: AbortSignal,
  data?: object,
): Promise<T> {
  const response = await fetch(`/api/${path}`, {
    cache: "no-store",
    redirect: "error",
    mode: "same-origin",
    signal,
    ...(data && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(data),
    }),
  });
  const payload: unknown = await response.json();
  if (!response.ok) {
    const error = v.safeParse(v.object({ detail: name }), payload);
    throw new Error(
      error.success ? error.output.detail : `Review request failed (${response.status}).`,
    );
  }
  const result = v.safeParse(schema, payload);
  if (!result.success)
    throw new Error("Unexpected response from the review server. Check the running validator.");
  return result.output;
}

/** Fetch the initial list, or a new snapshot while validation is still in progress. */
export function readReview(signal: AbortSignal) {
  return request("entries", responses.entries, signal);
}

/** Read only validation counters between snapshots. */
export function readProgress(signal: AbortSignal) {
  return request("progress", responses.progress, signal);
}

/** Prevent a response for a different citekey from acquiring this row's controls. */
export async function readEntry(key: string, signal: AbortSignal) {
  const result = await request(`entry/${encodeURIComponent(key)}`, responses.entry, signal);
  if (result.entry_key !== key) throw new Error("The server returned a different reference.");
  return result;
}

/** Bind each explicit edit to the displayed revision. Never resubmit on a conflict. */
export function submit(command: Command, revision: string, signal: AbortSignal) {
  const path = "changes" in command ? "batch" : "restores" in command ? "undo" : "save";
  return request(path, responses.mutation, signal, { ...command, revision });
}

/** Render the exact submitted edit without writing. Reject a stale preview before confirmation. */
export async function preview(command: Command, revision: string, signal: AbortSignal) {
  const result = await request("preview", responses.preview, signal, { ...command, revision });
  if (result.revision !== revision) throw new Error("The review changed. Reload before saving.");
  return result.diff;
}

/** The server retries only failed checks and returns the complete, updated snapshot. */
export function retryFailed(revision: string, signal: AbortSignal) {
  return request("retry", responses.entries, signal, { revision });
}

/** Restore only matching declined proposals to this session without accepting any edits. */
export function resumeRejected(
  rejected: (Target & { signature: string })[],
  revision: string,
  signal: AbortSignal,
) {
  return request("resume", responses.mutation, signal, { revision, rejected });
}
