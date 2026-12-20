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

### Lookup and matching

The validator records whether each provider found a record, found no record, failed, or was skipped. A record with a matching DOI, arXiv ID, or PMID establishes that the identifier resolved. To confirm the cited work, the validator also requires agreement on normalized title, author list, and year.

Where discovery is needed, search results can suggest an identifier for a separate lookup. Multiple plausible identifiers, insufficient evidence, disagreements, and incompatible publication versions require review. A preprint's link to its published article is evidence of a relationship between two records. The validator does not use it to replace the cited version.

### Field proposals

A proposal records the field, original value, candidate value, provider, and match rationale. The validator limits proposals to fields supported by the confirmed evidence. Automatic edits fill missing fields with a single candidate value. Conflicting candidate values and eligible changes to populated fields require an individual choice. Populated DOI and arXiv identifiers, title, author, and year are protected from replacement by the validator.

## Saving

The CLI and GUI use the same writer. It patches eligible field values in the original text and inserts new fields at verified positions. Citekeys, comments, macros, custom fields, and supported custom entry types retain their original text outside the edited spans. The writer refuses to replace a field expressed as a macro or concatenation.

Before replacing the destination, the writer checks that the patched bibliography reparses to exactly the intended entries and that the input and destination snapshots still match the review. It verifies a temporary sibling file and then replaces the destination atomically. If validation is incomplete or the filesystem cannot perform the replacement, the save fails. After external edits, restart validation and review the new proposals.
