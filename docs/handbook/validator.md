# The validator

## Purpose and sources of truth

The validator checks a manuscript's BibTeX bibliography for missing or conflicting reference metadata and can compare its citekeys with a compiled citation artifact. The author controls which bibliography to write and which proposed populated fields to accept in browser review.

| Area | Source of truth |
| --- | --- |
| Manuscript citations and local edits | The supplied `.bib` file is the authority for citekeys and local values. The optional `.aux` or `.bcf` provides the keys used by the compiled manuscript. |
| Pending review | Validation and proposals refer to the original bibliography snapshot. The GUI keeps rejections and applied choices in memory for the current review. |
| Published metadata | Providers supply evidence. The matching rules decide whether it identifies the cited publication and which field proposals are eligible. |
| Runtime behavior | [The package](../../reference_validator/) implements validation, metadata lookups, and writes. The [compatibility module](../../validate_bibtex.py) exposes the public imports and CLI, and [packaging metadata](../../pyproject.toml) defines the installed command. |
| Verification | The [test suite](../../tests/) exercises offline regression cases and manuscript compilation. The smoke check below exercises the documented command path. |

## Architecture and trust boundaries

The CLI and GUI use [`BibTeXValidator`](../../reference_validator/validator.py). The [source layer](../../reference_validator/source.py) retains the original UTF-8 text and maps parsed records to source positions. Duplicate or unparsed declarations surface as source issues. Schema normalization is confined to the lint view. Parallel workers return a result per parsed entry in source order, including failed workers.

The [provider layer](../../reference_validator/providers.py) records found, absent, failed, and skipped outcomes. It bounds requests per provider and caps attempts. In offline mode it skips every provider. The [matching rules](../../reference_validator/matching.py) require identifier confirmation and corroborating title, author, and year before allowing a proposal to be applied. Search can nominate an identifier for verification. A successful lookup can still point to a different publication or version.

The default CLI invocation reports without writing the bibliography. The report writer applies the historical `bibtex_` filename prefix before checking for collisions. JSON is versioned and keeps progress and diagnostics on standard error. Strict mode uses the report's findings and incomplete classifications. [Citation checks](../../reference_validator/citations.py) compare keys in one supplied artifact with the input bibliography.

CLI updates and browser accept, bulk accept, and restore use the same writer. Bulk acceptance only fills eligible missing fields. Selectable conflicts on confirmed works require an individual choice. The writer checks snapshots and destination paths, patches exact source spans, reparses the candidate, and atomically replaces the destination. Stale input or output, ambiguous source spans, and incomplete validation block saves. The GUI advances saved state after the writer succeeds. Rejections affect only the review session.

## Verification

From the repository root, run the offline regression suite in an existing project environment. It exercises provider responses with fixtures, source-text preservation, GUI edit handling, strict statuses, and citation artifacts. The manuscript test requires pdfLaTeX and Biber for end-to-end compilation and skips that check locally if either tool is unavailable. CI requires both and runs the suite with external networking disabled.

```bash
uv run --offline --no-sync python -m unittest discover -s tests
```

Use this command-line smoke check to exercise a report and a separate destination. It checks read-only validation, the JSON citation result, and byte-for-byte preservation of the input when an offline update has no eligible provider additions.

```bash
uv run --offline --no-sync python -B - <<'PY'
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

fixture = b"""@article{lee2025,
  title = {{BERT} in practice},
  author = {Lee, Jane},
  journal = {Example Journal},
  year = {2025},
  volume = {4},
  pages = {15--23}
}
"""

with TemporaryDirectory() as directory:
    source = Path(directory) / "references.bib"
    output = source.with_name("updated.bib")
    aux = source.with_name("manuscript.aux")
    source.write_bytes(fixture)
    aux.write_text(r"\citation{lee2025}", encoding="utf-8")
    command = [sys.executable, "-m", "validate_bibtex", str(source), "--offline"]
    checked = subprocess.run(
        command + ["--json", "--strict", "--citations", str(aux)],
        check=True, capture_output=True, text=True,
    )
    report = json.loads(checked.stdout)
    assert report["schema_version"] == 1
    assert report["summary"]["total_entries"] == 1
    assert report["citations"]["keys"] == ["lee2025"]
    assert report["citations"]["undefined"] == []
    assert source.read_bytes() == fixture
    subprocess.run(command + ["--update", "--output", str(output)], check=True)
    assert output.read_bytes() == source.read_bytes() == fixture
PY
```

The [test workflow](../../.github/workflows/tests.yml) also builds a wheel, installs it into a clean environment, and exercises the console command, module invocation, and public imports. Fixture results establish the tested behavior. Live provider coverage and real-world match rates depend on the bibliographies and provider responses.

## Changes and distribution

Check changes at their normal entry points and update this topic when responsibilities, write paths, or verification steps change. The [docs workflow](../../.github/workflows/docs.yml) builds the Sphinx guide on pull requests and publishes it from `main`.
