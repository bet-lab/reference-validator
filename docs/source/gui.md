# Interactive GUI Guide

## Launching the GUI

```bash
bibtex-validator references.bib --gui
bibtex-validator references.bib --gui --output references_enriched.bib
```

Use `uv run bibtex-validator` in a uv project. After validation, the tool opens the local review page in your default browser. The default address is `http://127.0.0.1:8010/`. Use `--port` to choose another port. Add `--offline` to inspect local findings without sending metadata requests.

The first command saves accepted changes in place. The second command saves to a separate bibliography based on the input. Opening the GUI does not write either bibliography.

## Reviewing an Entry

The summary shows the share of entries that need attention and counts the review, conflict, difference, and identical fields. The entry selector shows `+N` for proposed additions and `!N` for conflicts. Select a citekey to see the match decision, lint messages, and comparison table.

The table shows the local value, candidate, source, status, and actions. Open **Provider checks** to see lookup outcomes and the metadata each provider returned. If a field has several candidate sources, the source selector shows the corresponding value and rationale.

| Status | Meaning |
| --- | --- |
| Review | A candidate value is available for a missing field. |
| Conflict | The candidate differs from a populated value. |
| Different | A comparison classified the difference as minor. |
| Identical | A comparison recorded agreement on the value. |
| Local | The field has only a local value in the comparison. |
| Saved | The accepted edit was written to the destination. |
| Rejected | The proposal was dismissed for this review session. |

Some findings have no selectable correction. Use the match rationale and provider outcomes to see why a record needs review.

## Accepting, Rejecting, and Undoing

| Action | Effect |
| --- | --- |
| **Accept** | Save the selected candidate for one field. Use this control for an eligible conflict on a confirmed work. |
| **Reject** | Dismiss a proposed field in this session. |
| **Accept All** | Fill eligible missing fields in the current entry. |
| **Reject All** | Dismiss the pending proposals for the current entry. |
| **Accept All Entries** | After confirmation, fill eligible missing fields across the bibliography. |
| **Undo** | Restore the original value or remove a newly added field through the same checked writer. For rejected proposals, return the proposal to review. |

An acceptance writes immediately. Rejections affect only the review session. Bulk acceptance leaves conflicts pending for individual review. On a failed save, the browser displays the reason and retains the previous saved state. If the source or destination changed outside the review, restart validation before trying to save again.

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| Left or Up arrow | Previous entry |
| Right or Down arrow | Next entry |
| Home or End | First or last entry |
| Page Up or Page Down | Move by ten entries |
| Esc | Clear selection |

These shortcuts apply when focus is outside an input or selector. See the [validation logic](logic.md) for how the validator decides which changes can be saved.
