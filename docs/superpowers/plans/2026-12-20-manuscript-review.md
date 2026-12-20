# Manuscript review implementation

The user approved implementation on 20 December 2026 against `9e1919f`. UI merge approval is pending. [Approved scope](../specs/2026-12-20-manuscript-review.md)

| Role | Authority |
| --- | --- |
| Purpose | [Maintainer handbook](../../handbook/validator.md#purpose-and-sources-of-truth) |
| Architecture | [Validation and write paths](../../handbook/validator.md#architecture-and-trust-boundaries) |
| Verification | [Offline checks and command smoke test](../../handbook/validator.md#verification) |

## Implementation and verification checklist

- [ ] Queue across multiple filtered pages and across the library. Change the filter, reveal all queued entries, and confirm the save still covers the intended selection. Inspect the destination in both write modes.
- [ ] Exercise batch, per-field, and grouped undo previews with disposable inputs. Check in-place, new output, and existing output diffs against the bytes written. Cancel and race a stale revision or file change to verify refusal without changes to the destination or pending choices.
- [ ] Confirm duplicates appear under errors with side-by-side source declarations and original line numbers. Reject writes on duplicate keys.
- [ ] Stub worker and provider failures and retry. Verify only failed entries rerun, source ordering stays stable, and mutations remain locked during retry or if a failure remains.
- [ ] Exercise keyboard focus, list and detail navigation, dialog dismissal, and notice undo. Verify a rejection can be undone without a disk write. Check access to review tools and return to the selected entry on a narrow viewport.
- [ ] Start the installed GUI with one compiled `.aux` and one `.bcf` in separate reviews. Check aliases, undefined keys, wildcard handling, artifact-scoped unused entries, and edit refusal with a malformed or unreadable artifact. Check the submission dialog with DOI findings, errors, and duplicates. Verify it leaves entries intact.
- [ ] Reload and restart the same origin to verify explicit draft resume for queue, rejections, and deferrals. Check changed paths, contents, mode, and proposals. Resume matching choices only and verify no file write.
- [ ] Run the offline Python and frontend checks, regenerate the shipped assets, and build the Sphinx guide with warnings treated as errors. Use the normal command path and show the rendered UI for approval before merge.
