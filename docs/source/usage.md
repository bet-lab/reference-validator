# Usage

Run the validator on a UTF-8 BibTeX file. The examples assume `bibtex-validator` is on your path. In a uv project, use `uv run bibtex-validator`.

## Quick Start

```bash
bibtex-validator references.bib
bibtex-validator references.bib --gui
```

The first command prints a text report and leaves the bibliography untouched. The second opens the local review as soon as local diagnostics are ready and shows progress while metadata checks run. Both commands normally perform metadata lookups. See the [GUI guide](gui.md) for interactive review and batch saves.

## Command-Line Options

| Option | Behavior |
| --- | --- |
| `bib_file` | Required input bibliography. |
| `-h`, `--help` | Show help and exit. |
| `-u`, `--update` | Fill eligible missing fields on confirmed matches. Without `--output`, write in place. |
| `-o PATH`, `--output PATH` | Set the destination bibliography. Requires `--update` or `--gui`. |
| `-r PATH`, `--report PATH` | Write the report to a file. The filename gains a `bibtex_` prefix unless it already has one. |
| `-d SECONDS`, `--delay SECONDS` | Set the minimum interval between requests to the same provider. Use a finite, nonnegative value. Default 1.0. |
| `--workers N` | Set the number of parallel entry workers. Use a positive integer. Default 30. |
| `--no-progress` | Hide per-entry progress in the terminal. |
| `--gui` | Open the local browser review after local diagnostics, with metadata validation in the background. |
| `--port N` | Set the local GUI port from 1 through 65535. Default 8010. |
| `--offline` | Run local checks, skip all provider calls, and leave publication metadata unverified. |
| `--json` | Render the report as versioned JSON. |
| `--strict` | Return distinct exit codes for findings and incomplete checks. |
| `--citations AUX_OR_BCF` | Compare citekeys from one compiled LaTeX `.aux` or Biber `.bcf` file with this bibliography. |

`--gui` is incompatible with `--update`, `--report`, `--json`, and `--strict`. Combine it with `--offline` for local review or with `--citations` to include compiled manuscript checks in the browser.

## Updating and Reporting

```bash
bibtex-validator references.bib --update
bibtex-validator references.bib --update --output references_enriched.bib
bibtex-validator references.bib --report validation_report.txt
```

Updates apply after validation. Automatic updates fill eligible missing fields and leave populated fields for individual review. A separate destination is based on the input bibliography and can replace an existing copy, even if there are no eligible additions. If the input has no parsed entries, the validator refuses to replace a separate nonempty file.

Validation refuses bibliography writes on duplicate keys, unparsed source, worker or provider failures, and stale file snapshots. Unparsed source includes likely entries missing their initial `@` and declarations starting after `%` on the same line, even when the opening brace or parenthesis appears on a later line. Classic BibTeX can read a percent-prefixed entry that Biber treats as a comment. Use distinct report and bibliography paths. Path checks use the effective report filename, including its prefix, and reject unsafe write targets such as symlinks and hard links.

## Manuscript Checks and JSON

```bash
bibtex-validator references.bib --offline --json --strict --citations manuscript.aux
bibtex-validator references.bib --offline --json --citations manuscript.bcf --report validation.json
bibtex-validator references.bib --offline --gui --citations manuscript.bcf
```

Compile the manuscript first. The citation check reads explicit citekeys in the supplied artifact in first-citation order, including members of Biber entry sets. It compares them with the single supplied bibliography. A cited key that matches an entry's citekey resolves to that entry. Biber `.bcf` files and biblatex `.aux` records resolve other keys through comma-separated aliases in the bibliography's `ids` fields. The report preserves the keys recorded in the artifact. Classic BibTeX `.aux` records match bibliography entry keys. If several entries list the same cited alias, the command-line check counts the citation as defined, while the GUI review reports the ambiguity and locks edits. Cited keys from other bibliographies can appear undefined. The check records a wildcard such as `\nocite{*}` and checks any explicit keys. It reads only the supplied file, so keys recorded exclusively in included `.aux` files are outside its coverage.

The check reports an error when the file cannot be read, when a recognized `.aux` citation command is malformed, or when a `.bcf` file is XML the parser cannot read, declares a document type, or has a root element other than `controlfile`. It does not validate the rest of a `.bcf` file, and it skips `.aux` lines it does not recognize, so it cannot tell whether a file is complete, for example after an interrupted compile. Recompile the manuscript before checking.

In GUI mode, open the [submission check](gui.md#checking-a-manuscript) for manuscript and bibliography findings. It also lists bibliography entries that the supplied file does not cite. That list covers only the supplied file, and the review never removes entries. The command-line report has no unused-entry list. A citation file that cannot be read or parsed locks GUI edits.

With `--json`, the report has `schema_version: 1` and includes the input `file`, a summary, source issues, entries in input order, provider evidence, proposals, applied fields, and a citation result if requested. The citation result lists the cited `keys`, the `undefined` keys, whether a `wildcard` was recorded, and any `error`. The report also includes `has_findings` and `incomplete`, which decide the strict exit codes. Progress and diagnostics, including citation file errors, go to standard error. The report goes to standard output or, with `--report`, to the prefixed file. The second example writes `bibtex_validation.json`.

### Exit Codes

| Code | Meaning |
| --- | --- |
| 0 | Normal completion. In default mode, read-only findings and reported incomplete validation can still return 0. |
| 1 | Operational error, such as an unreadable bibliography, a refused save, or, without `--strict`, a citation file that cannot be read or parsed. |
| 2 | Invalid arguments or unsafe destination options. |
| 3 | Strict mode found actionable issues: a local error or warning, such as a missing required or recommended field; conflicting metadata or a proposal that needs an individual choice; a match that is unverified or needs review; or an undefined citation. |
| 4 | Strict mode encountered an incomplete check, such as a provider or worker failure, source issue, or a citation file that cannot be read or parsed. Takes precedence over 3. |

Skipped lookups in offline mode are intentional and do not make the check incomplete. Local findings still count, so `--offline --strict` returns 3 for an article without `volume` or `pages`. See [local checks](logic.md#local-checks) for the fields each entry type requires. `--strict` changes the exit status. Use it without `--update` when the command is intended only as a check.

## Python

```python
from validate_bibtex import BibTeXValidator

validator = BibTeXValidator(bib_file="references.bib", offline=True)
results = validator.validate_all(show_progress=False)
print(validator.generate_report())
```

See the [API reference](api.rst) for result types and save methods.
