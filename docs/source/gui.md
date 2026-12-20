# Interactive GUI Guide

## Launching the GUI

```bash
bibtex-validator references.bib --gui
bibtex-validator references.bib --gui --output references_enriched.bib
bibtex-validator references.bib --gui --offline
```

Use `uv run bibtex-validator` in a uv project. The review opens in your browser when local diagnostics are ready. You can browse and search while the progress indicator counts completed metadata checks. Editing is disabled while validation is running.

The default address is `http://127.0.0.1:8010/`. Use `--port` to choose another port. With `--offline`, providers are skipped and publication metadata remains unverified. Opening the GUI leaves the bibliography untouched. Saves go to the input file by default or to the destination supplied with `--output`.

## Reviewing References

Search by citekey, author, title, year, or DOI. The list keeps references in bibliography order. **Original line** gives the entry's position in the input file when you opened the review. Inserting fields can move later entries in the saved file.

Select a reference to inspect its local diagnostics, match rationale, field proposals, and provider evidence. A local error, a failed provider check, and a provider search that found no record are distinct outcomes.

| Filter | Shows |
| --- | --- |
| **All** | Every entry matching the search. |
| **Needs attention** | Entries that need review, including local errors, failed checks, and pending proposals. |
| **Errors** | Entries with local errors or failed checks. |
| **Conflicts** | Entries with conflicts or minor metadata differences. |
| **Fills** | Entries with proposed values for missing fields. |
| **Verified** | Confirmed matches with no outstanding findings that need attention. |
| **Queued** | Entries with unsaved fills in this tab. |

Some findings have no selectable correction. Inspect the rationale and provider outcomes to see why a change is unavailable.

## Saving Changes

- Queue eligible missing fields one at a time or use **Queue all fills** to collect them across the bibliography. Use **Queued** to review them, then choose **Save queued** to apply the full queue in one checked write. Queueing leaves the files untouched. The queue lives in the current browser tab and is cleared on reload.
- For a selectable conflict or another proposal that needs an individual choice, select a provider and save that field explicitly. This writes the field immediately.
- **Reject** dismisses a proposal for this review session. Use **Undo** on a rejected field to bring its proposal back. Undoing a saved field writes the original value back or removes the newly added field.

A provider failure blocks edits. If the review changes in another tab, reload to get the current revision. If the input or destination changes on disk, restart validation. A refused batch leaves the destination and queue as they were.

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| `/` | Focus search. |
| `J` or Right or Down arrow | Move to the next listed entry. |
| `K` or Left or Up arrow | Move to the previous listed entry. |
| `N` | Move to the next listed entry that needs attention. |
| `A` | Queue the next eligible fill for the selected entry. |
| `U` | Undo the last queued fill. |
| `?` | Show the full shortcut list. |

Shortcuts pause while you type or select a provider. See the [validation logic](logic.md) for which changes can be saved.
