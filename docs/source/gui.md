# Interactive GUI Guide

## Launching the GUI

```bash
bibtex-validator references.bib --gui
bibtex-validator references.bib --gui --output references_enriched.bib
bibtex-validator references.bib --gui --offline --citations manuscript.bcf
```

Use `uv run bibtex-validator` in a uv project. The review opens in your browser when local diagnostics are ready. You can browse and search while the progress indicator counts completed metadata checks. Editing is disabled while validation is running.

The default address is `http://127.0.0.1:8010/`. Use `--port` to choose another port. With `--offline`, providers are skipped and publication metadata remains unverified. Opening the GUI leaves the bibliography untouched. The review shows the exact destination and whether saves write in place or to a separate output.

## Reviewing References

Search by citekey, author, title, year, or DOI. The list keeps references in bibliography order. **Original line** gives the entry's position in the input file when you opened the review. Inserting fields can move later entries in the saved file.

Select a reference to inspect its local diagnostics, match rationale, field proposals, and provider evidence. A local error, a failed provider check, and a provider search that found no record are distinct outcomes.

| Filter | Shows |
| --- | --- |
| **All** | Every entry matching the search. |
| **Needs attention** | Entries with local errors, duplicate citekeys, failed checks, or pending proposals, and entries whose match is neither confirmed nor skipped, such as an identity mismatch or a match that needs review. Entries still being checked and skipped matches, such as those in an offline review, do not count on their own. |
| **Errors** | Entries with local errors or failed checks. |
| **Conflicts** | Entries with pending proposals that would change a populated field, including minor differences from provider metadata. An entry leaves this filter when its last such proposal is saved or rejected. |
| **Fills** | Entries with proposed values for missing fields, including fields where providers disagree and you choose a value individually. |
| **Verified** | Confirmed matches that need no attention. Local warnings, such as a missing recommended field, can remain. |
| **Queued** | Entries with unsaved fills. |
| **Deferred** | Entries marked for later review. |

Use **Errors** to find duplicate citekeys. Select a duplicate to compare the declarations' titles, authors, years, and DOIs with their input line numbers. Correct duplicate keys in the bibliography and restart the review before saving changes.

Some findings have no selectable correction. Inspect the rationale and provider outcomes to see why a change is unavailable. If a worker or provider check fails, use **View errors** to see affected entries and **Retry failed** to check them again. Completed entries keep their results and order. Retry is available only in an online review with no other blocking issue, such as duplicate citekeys. Otherwise correct the cause and restart the review. Saves and proposal decisions remain locked until validation completes without failures.

## Saving Changes

- Choose **Queue** for one eligible missing field, **Queue fills** in a reference for all of its eligible fields, **Queue results** for every page matching the current search and filter, or **Queue all** for the entire bibliography. **Show all queued** clears the search and shows every queued reference. **Clear queue** empties the queue without changing either file.
- **Save queued** previews all queued fields, including hidden ones. Read the unified BibTeX diff and check the destination before choosing **Confirm save**. For a selectable conflict or other manual proposal, choose a provider and preview and confirm that field separately.
- In-place saves compare against the current input. A separate output that already exists is compared against its current contents, so the diff shows what will be replaced. For a new output, the diff compares against the input bibliography.
- Use **Undo save** in the confirmation notice to review and confirm a new diff. Undoing a batch restores its saved fields together. **Restore original** restores one saved field. **Undo rejection** returns a dismissed proposal to review without writing the bibliography.

Queueing and previewing leave the files untouched. Reload if the review reports a conflict with another tab. A confirmed save can change the review even when the destination already matches. The reload prompt warns that unsaved choices in the current tab will be lost. If the input or destination changes on disk, restart validation. A refused batch leaves the destination and queue as they were.

On a narrow screen, choose **Checks** in the header to open submission checks. The queue controls appear below the header when there are eligible or queued fields. Choose **List** to return from a reference to the list.

## Checking a Manuscript

Compile the manuscript, then pass its `.aux` or `.bcf` file with `--citations`. Open the submission check to review bibliography errors, DOI status, duplicate citekeys, and citation findings together. A missing citekey appears in the supplied file and has no match in this bibliography. A wildcard such as `\nocite{*}` includes the whole bibliography while the review still checks explicit keys.

A cited key that matches an entry's citekey resolves to that entry. Biber `.bcf` and biblatex `.aux` records resolve other keys through aliases in the bibliography's `ids` fields. If a cited alias belongs to several entries, the review names the entries and still reports independently missing citekeys. Alias ambiguity locks edits and prevents a citation coverage result. Keep the alias on the intended entry only, then recompile the manuscript and reopen the review.

The check reads one citation file against one bibliography. Check whether a missing citekey is present in another `.bib` file used by the manuscript. Before removing an entry absent from the supplied file, check included `.aux` files and other documents that use the same bibliography. A citation file that cannot be read or parsed locks edits. The check skips `.aux` lines it does not recognize, so recompile the manuscript before reviewing. The submission check never deletes entries. [Command-line citation check](usage.md#manuscript-checks-and-json)

## Resuming a Draft

Choose **Review later** to mark a reference and find it again under **Deferred**. Drafts save queued fills, rejections, and deferrals in the browser's local storage. Saving or clearing a draft also needs Web Locks, which keep tabs from overwriting each other's choices. If draft saving is unavailable, keep the tab open to retain your current choices. Saving is also unavailable when the serialized draft exceeds 262,144 UTF-16 code units, which only a very large review reaches. To resume a saved draft, reopen the review in the same browser profile and at the same local address and port. The input and destination paths and contents, and the online or offline mode, must match. Wait for validation and choose **Resume**. Only choices that still match the current review are restored. Reading a saved draft needs only local storage, so **Resume** works without Web Locks, but the tab then keeps later choices in memory only.

Resuming a draft restores review decisions. A separate save confirmation is required to write the bibliography. If **Discard** cannot clear the saved draft, the copy remains in the browser and the current tab continues without resuming it. Drafts expire after 30 days, and the browser keeps up to eight recent drafts per address and port. Select the output filename in the header to open **File and draft settings**, then choose **Clear saved draft** to remove the browser copy for this review. Your current choices and bibliography stay unchanged.

## Keyboard Shortcuts

| Key | Action |
| --- | --- |
| `/` | Focus search. |
| `J` or Right or Down arrow | Move to the next listed entry. |
| `K` or Left or Up arrow | Move to the previous listed entry. |
| `Home` or `End` | Move to the first or last listed entry. |
| `Page Up` or `Page Down` | Move ten entries through the list. |
| `N` | Move to the next listed entry that needs attention. |
| `A` | Queue the next eligible fill for the selected entry. |
| `U` | Undo the last queued fill. |
| `Esc` | Close the active dialog or return to the list. |
| `?` | Show the full shortcut list. |

Use `Tab` and `Shift+Tab` to move focus through controls. Shortcuts pause while you type or select a provider. See the [validation logic](logic.md) for which changes can be saved.
