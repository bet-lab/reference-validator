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
    file: v.string(),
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
    changed: v.array(summary),
  }),
};

/** One complete or still-running pass over the bibliography. */
export type Review = v.InferOutput<typeof responses.entries>;
/** Source-order row and server-approved list of automatic fills. */
export type Entry = v.InferOutput<typeof summary>;
/** Per-entry evidence, immutable originals and latest accepted values. */
export type Detail = v.InferOutput<typeof responses.entry>;
/** One source's offer for a particular field. */
export type Proposal = v.InferOutput<typeof proposal>;

/** Only explicit commands are posted. Rejecting fields changes the review session only. */
export type Command =
  | { changes: { entry_key: string; field: string; source: string }[] }
  | { entry_key: string; accepted_fields: [string]; selected_sources: Record<string, string> }
  | { entry_key: string; rejected_fields: string[] }
  | { entry_key: string; field: string };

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
  const path = "changes" in command ? "batch" : "field" in command ? "restore" : "save";
  return request(path, responses.mutation, signal, { ...command, revision });
}
