# Manuscript review implementation

The user approved implementation on 20 December 2026 against `9e1919f`. [Approved scope](../specs/2026-12-20-manuscript-review.md)

| Role | Authority |
| --- | --- |
| Purpose | [Maintainer handbook](../../handbook/validator.md#purpose-and-sources-of-truth) |
| Architecture | [Validation and write paths](../../handbook/validator.md#architecture-and-trust-boundaries) |
| Verification | [Offline checks and command smoke test](../../handbook/validator.md#verification) |

## Implementation and verification checklist

These checks were completed locally at `00b5e2b`. Rerun the affected checks after later changes.

- [x] Queued across filtered pages and across the library. The filtering fixture contained 181 entries, with 90 matches and 91 excluded. Changed the filter, revealed the full queue, and confirmed the intended save scope and destination in both write modes.
- [x] Exercised batch, per-field, and grouped undo previews. Compared in-place, new output, and existing output diffs against the resulting bytes. Checked cancellation and refusal when another tab advanced the revision or a file changed on disk.
- [x] Confirmed that Errors shows duplicate source declarations with their original line numbers and that duplicate keys block writes.
- [x] Retried stubbed worker and provider failures. Confirmed that retry reruns only failed entries, preserves source order, and leaves mutations locked during retry or while failures remain.
- [x] Checked keyboard focus, list and detail navigation, dialog dismissal, and notice undo. Verified rejection undo without a disk write. In Chrome, checked review controls at viewport widths of 390, 768, 1024, and 1440 pixels, including return to the selected list entry on a phone.
- [x] Started the installed GUI separately with a compiled `.aux` and a compiled `.bcf`. Checked aliases, undefined keys, wildcard handling, absence from the supplied file, and edit refusal on a malformed or unreadable file. Checked DOI findings, errors, and duplicates in the submission dialog and verified that the dialog leaves entries intact.
- [x] Reloaded and restarted at the same browser origin to verify explicit draft resume for queued fills, rejections, and deferrals. Checked changes to paths, contents, mode, and proposals. Verified that resume restores matching choices without writing files.
- [x] Ran the offline Python and frontend checks, regenerated the shipped assets, and built the Sphinx guide with warnings treated as errors. Verified the CLI and GUI from an isolated wheel install and shared the rendered UI comparison.

## Pre-merge UI approval

Obtain the user's approval of the rendered UI comparison before merging UI changes.
