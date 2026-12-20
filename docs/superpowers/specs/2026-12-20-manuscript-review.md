# Review bibliography changes before manuscript submission

The user approved implementation of the prioritized GUI audit and four accompanying features on 20 December 2026 against `9e1919f`. The user's approval of the rendered UI comparison is a separate pre-merge step. [Implementation checklist](../plans/2026-12-20-manuscript-review.md)

The author should be able to review a manuscript's references, see exactly which file and lines will change, and return to unfinished decisions. Keep the bibliography as the authority for citekeys and local values. Preserve source text outside authorized edits. Use the existing local review, validation rules, and shared writer. See the [maintainer handbook](../../handbook/validator.md).

## Priority 1. Scope and inspect changes

- Queue eligible fills from the current search and filter across all matching pages or from the whole bibliography. Show when some queued entries are hidden and let the author reveal them. Show the exact destination and whether the write is in place or to a separate output.
- Require a unified diff of the actual BibTeX candidate and explicit confirmation for batch saves, per-field saves, and undo of saved changes. Compare against the current destination when it exists and against the input when creating an output. Recheck the revision and file snapshots before writing. Cancel, stale state, and refused operations leave files untouched.
- Treat duplicate citekeys as errors. Compare the original declarations using input line numbers. Keep writes locked while the source is ambiguous.

## Priority 2. Recover and navigate

- Retry only failed entries. Preserve completed results and source order. Keep mutations locked while validation runs or remains incomplete.
- Make search, list and detail navigation, and dialog focus usable by keyboard. Provide undo in action notices, with one undo for a saved batch. Rejections are review choices, and their undo leaves the bibliography untouched.

## Priority 3. Keep tools available on narrow screens

- Make queue and review tools reachable on a phone, and keep the current reference easy to find after returning to the list.

## Manuscript checks and local drafts

- Accept one compiled `.aux` or `.bcf` through `--gui --citations`. Resolve bibliography aliases for biblatex and Biber and check explicit keys even when a wildcard is present. Scope findings to the supplied file and bibliography. Show ambiguous aliases and independently unresolved citekeys, and lock edits on citation errors. Report findings without deleting entries.
- Provide a submission check dialog for bibliography errors, DOI status, duplicate citekeys, and manuscript findings.
- Store queued fills, rejections, and deferred entries in the browser. Bind drafts to the source and destination identities and contents and to validation mode. Offer to resume only choices that still match in the same browser origin. Resuming requires an explicit choice and leaves file contents untouched. Ask stale tabs to reload before accepting new decisions when another tab has changed the saved draft or advanced the review.
