# The validator

## Purpose and sources of truth

The validator checks a manuscript's BibTeX bibliography for missing or conflicting reference metadata. It can report findings, apply suggested changes from the command line, or let the author review them in a browser.

| Area | Source of truth |
| --- | --- |
| Manuscript citations and local edits | The supplied `.bib` file holds the author's citekeys and local values. A citekey is the entry label used by the manuscript, such as `lee2025`. |
| Pending review | The GUI holds a parsed bibliography and validation results in memory. Pending choices are session state. A save writes to the configured output path, which defaults to the input. |
| Published metadata | Registries and search services supply evidence about publications. The validator decides how to classify each response and propose values. |
| Runtime behavior | [`validate_bibtex.py`](../../validate_bibtex.py) defines validation, CLI flags, GUI routes, and writes. [`pyproject.toml`](../../pyproject.toml) defines the installed `bibtex-validator` command. |
| Verification | The procedure below defines the offline smoke check. Its exit status and assertions are the execution evidence. |

## Architecture and trust boundaries

The distribution installs one Python module. The CLI and GUI share `BibTeXValidator`. It loads the `.bib` file into a `bibtexparser` database, normalizes entries for checks, looks up external metadata, and collects a `ValidationResult` for each entry whose validation completes. A result records suggested updates, conflicts, minor differences, and lint findings. An exception in an entry's validation task is printed to the console and leaves that entry absent from the results. The CLI prints or writes a report. The GUI starts after the initial validation and presents the results for review.

The validator uses identifiers such as DOIs and arXiv IDs when available. Some providers also search by title. Where providers offer competing values, `validate_entry` applies a fixed source priority to select the default result for each field. A DOI found through a search can be marked valid before an identifier lookup confirms the corresponding work. A provider failure can appear as a missing record in the report. Review the match and the source before treating those results as evidence about the publication.

The default CLI invocation prints its report and leaves the bibliography untouched. Validation can still make network requests. `--report` prefixes the report filename with `bibtex_` unless it already starts with that prefix. The report overwrites the bibliography if the resulting path points to the input, even without `--update`.

With `--update`, the CLI first rewrites the output from the parsed data, then runs validation and applies the fields classified as updates. A failure after the initial write can therefore leave changes on disk. The GUI supports per-field selection and can also apply conflicts in a bulk accept. Combining `--gui` with `--update` triggers the initial rewrite before the browser opens.

The shared save routine rewrites the whole bibliography and filters fields through a per-entry-type allowlist. The GUI's per-entry save writes the in-memory bibliography directly, while bulk accept and restore use the shared save routine. The parser can omit nonstandard entry types such as `@online`. Writes can alter comments and formatting, and the allowlist can remove local fields. The file is opened directly for writing, so interruption can leave a partial file. External edits made after the validator loads a bibliography can be overwritten on save. Use a disposable copy when checking write behavior.

## Verification

Run the smoke check after a change to the CLI, parser, or writer. Use the repository root and an existing environment with the project dependencies installed. The command uses a temporary fixture and stubs external lookup. It checks that the default CLI returns successfully, reports one entry, and leaves the input byte-for-byte intact. It also checks that an explicit update to a separate path produces a readable bibliography with the same citekey and leaves the input intact.

```bash
uv run --offline --no-sync python -B - <<'PY'
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import bibtexparser
from validate_bibtex import BibTeXValidator, main

fixture = b"""@article{lee2025,
  title = {{BERT} in practice},
  author = {Lee, Jane},
  journal = {Example Journal},
  year = {2025}
}
"""

with TemporaryDirectory() as directory:
    source = Path(directory) / "references.bib"
    output = Path(directory) / "updated.bib"
    source.write_bytes(fixture)
    report = StringIO()
    cli_args = ["bibtex-validator", str(source)]
    update_args = cli_args + ["--update", "--output", str(output)]
    with patch.object(BibTeXValidator, "_fetch_concurrently", return_value={}):
        with patch("sys.argv", cli_args):
            with redirect_stdout(report):
                assert main() == 0
        assert "Total entries: 1" in report.getvalue()
        assert source.read_bytes() == fixture
        with patch("sys.argv", update_args):
            assert main() == 0
    with output.open(encoding="utf-8") as saved:
        citekeys = [entry["ID"] for entry in bibtexparser.load(saved).entries]
    assert citekeys == ["lee2025"]
    assert source.read_bytes() == fixture
PY
```

The checked-in `.bib` examples are input fixtures. The repository has no automated product test suite or quantitative gate for match accuracy or lossless writes. The smoke check leaves provider failures, match accuracy, source-text preservation on update, interrupted writes, and GUI save behavior unverified.

## Changes and distribution

Check changes against the runtime paths that use them and update this topic when a responsibility, write path, or verification step changes. The CLI and browser review run on the user's machine. The checked-in workflow builds the Sphinx user guide on pull requests and publishes it from `main`. The [docs workflow](../../.github/workflows/docs.yml) owns those deployment steps.
