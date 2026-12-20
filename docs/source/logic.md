# Internal Logic

## Validation Pipeline

```{mermaid}
flowchart TD
    A[Read BibTeX source and locate entries] --> B[Lint each entry and extract identifiers]
    B --> C[Collect provider evidence or skip lookups]
    C --> D[Check publication identity and version]
    D --> E[Report results in source order]
    E --> F[Apply eligible updates or explicit GUI selections]
    F --> G[Reparse patched text and replace the destination atomically]
```

### Parsing and linting

The validator reads UTF-8 source and checks source boundaries against the parsed entries. It reports duplicate citekeys, duplicate fields, and unparsed declarations. Linting uses a normalized copy of the fields. Entry checks can run in parallel, but results stay in source order and include entries whose checks raised an exception.

### Local checks

Local checks need no provider, so they also run with `--offline`. Each entry type has required fields, reported as errors, and recommended fields, reported as warnings. A blank field counts as missing.

| Entry type | Required (error) | Recommended (warning) |
| --- | --- | --- |
| `article` | `author`, `title`, `journal`, `year` | `volume`, `pages` |
| `book` | `title`, `year`, and `author` or `editor` | |
| `inproceedings`, `conference` | `author`, `title`, `booktitle`, `year`, `pages` | |
| `incollection` | `author`, `title`, `booktitle`, `year`, `pages` | `chapter` |
| `inbook` | `title`, `year`, `chapter`, `pages`, and `author` or `editor` | |
| `proceedings`, `manual`, `booklet` | `title`, `year` | |
| `techreport`, `report` | `author`, `title`, `institution`, `year` | `number` |
| `mastersthesis`, `phdthesis` | `author`, `title`, `school`, `year` | |
| `unpublished` | `author`, `title`, `note`, `year` | |
| `misc`, `online` | `year` | |

Entry types are matched without regard to case. Other types, such as `@dataset`, have no field rules. When an entry has no `journal`, `address`, or `year` field, the validator reads biblatex `journaltitle`, `location`, or the first four-digit year in `date` in its place. A biblatex article with `journaltitle` and `date = {2020-01-02}` therefore passes the `journal` and `year` checks, but a blank `journal = {}` still counts as missing. An `inproceedings` or `proceedings` entry with no `booktitle` field also receives a warning when its `note` or `howpublished` mentions a venue: "conference", "workshop", "symposium", "proceedings", "presented at", or "submitted to".

The JSON report gives each finding a code: `missing_required`, `missing_required_any` for an author-or-editor pair, `missing_recommended`, or `venue_unstructured`. In strict mode, errors and warnings both return [exit code 3](usage.md#exit-codes).

Identifier checks also need no provider. An invalid DOI or PubMed ID, conflicting identifiers, an unrecognized arXiv identifier, both preprint and publication identifiers, or a `crossref` or `xdata` field marks the entry for review, even with `--offline`. The report shows this as the entry's `decision`, with status `review` and the reason, rather than as a lint code. Strict mode also returns 3 for it.

### Lookup and matching

The validator records whether each provider found a record, found no record, failed, or was skipped. A record with a matching DOI, arXiv ID, or PMID establishes that the identifier resolved. To confirm the cited work, the validator also requires agreement on normalized title, author list, and year.

Ordinary title text ignores capitalization and protective braces, so `{DNA}` can match `DNA`. Titles containing TeX commands or math markers require an exact match after trimming surrounding whitespace. For example, `On $a^{b}c$` and `On $a^{bc}$` describe different expressions.

The validator also checks `journal` and `journaltitle` for modern arXiv identifiers. A citation such as `arXiv preprint arXiv:2501.11111v1` requests that specific version. A different identifier or version cannot supply an update.

Where discovery is needed, search results can suggest an identifier for a separate lookup. Multiple plausible identifiers, insufficient evidence, disagreements, and incompatible publication versions require review. A preprint's link to its published article is evidence of a relationship between two records. The validator does not use it to replace the cited version.

### Field proposals

Entries containing `crossref` or `xdata` are review-only. A field that looks missing locally may inherit a value from another record. The validator reports lookup evidence for these entries and offers no edits that could override inherited values.

A proposal records the field, original value, candidate value, provider, and match rationale. Proposals come only from confirmed evidence and cover `doi`, `journal`, `booktitle`, `publisher`, `volume`, `number`, `pages`, `issn`, `isbn`, and `url`, and from arXiv, `eprint` and `eprinttype`. The validator never proposes `title`, `author`, or `year`, and proposes `doi`, `eprint`, or `eprinttype` only when that field is empty. An entry with `journaltitle` receives no `journal` proposal, and one with `archiveprefix` receives no `eprinttype` proposal.

Automatic edits fill missing fields with a single candidate value. Conflicting candidate values and eligible changes to populated fields require an individual choice.

Provider evidence holds each provider's record mapped to BibTeX fields. The validator joins a Crossref subtitle to the title, writes authors as a BibTeX name list, normalizes DOIs, replaces a hyphen or en dash between two digits in page ranges with `--`, and removes surrounding whitespace. It drops the DOI and journal from arXiv records because they describe the later published version. Other text keeps the provider's wording. In publication text proposals, the validator escapes `&`, `%`, `#`, `$`, and `_` once for LaTeX. For example, both `Energy & Buildings` and `Energy \& Buildings` yield `Energy \& Buildings`. This conversion leaves local text, DOIs, URLs, and eprint fields alone.

The validator skips a publication field if any confirmed source supplies ambiguous text for it. This includes TeX commands, braces, angle brackets, HTML entities, carets, tildes, ASCII control characters, and multiple unescaped dollar signs that could delimit math. Check the evidence and enter such values by hand.

## Saving

The browser displays local findings while provider checks run. Retrying after a failure reruns only failed entries and keeps results in source order. Editing requires completed validation without failures, a readable and parseable citation artifact if one was supplied, and a current review revision.

The browser previews a unified diff for each queued batch, manual field edit, or undo of saved changes. Previewing uses the same authorization, snapshot, and reparse checks as writing. Confirming a batch writes its eligible fills together. A selectable conflict or other manual proposal is saved separately with the chosen provider.

The CLI and GUI use the same writer. It patches eligible field values in the original text and inserts new fields at verified positions. Citekeys, comments, macros, custom fields, and supported custom entry types retain their original text outside the edited spans. The writer refuses to replace a field expressed as a macro or concatenation.

Before replacing the destination, the writer checks that the patched bibliography reparses to exactly the intended entries and that the input and destination snapshots still match the review. It verifies a temporary sibling file and then replaces the destination atomically. If validation is incomplete or the filesystem cannot perform the replacement, the save fails. After external edits, restart validation and review the new proposals.
