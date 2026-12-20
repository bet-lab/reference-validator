# The validator

## Purpose and sources of truth

The validator checks a manuscript's BibTeX bibliography for missing or conflicting reference metadata and can compare its citekeys with a compiled citation artifact. The author controls which bibliography to write and which proposed populated fields to accept in browser review.

| Area | Source of truth |
| --- | --- |
| Manuscript citations and local edits | The supplied `.bib` file is the authority for citekeys and local values. The optional `.aux` or `.bcf` supplies the citation keys recorded in that file. |
| Pending review | Validation and proposals refer to the original bibliography snapshot. The client holds the queue and deferrals. The server keeps rejections and applied choices for the current review. Browser-local drafts store resumable choices for a matching review. |
| Published metadata | Providers supply evidence. The matching rules decide whether it identifies the cited publication and which field proposals are eligible. |
| Runtime behavior | [The package](../../reference_validator/) implements validation, metadata lookups, and writes. The [compatibility module](../../validate_bibtex.py) exposes the public imports and CLI, and [packaging metadata](../../pyproject.toml) defines the installed command. |
| Verification | The [test suite](../../tests/) exercises offline regression cases and manuscript compilation. The smoke check below exercises the documented command path. |

## Architecture and trust boundaries

The CLI and GUI use [`BibTeXValidator`](../../reference_validator/validator.py). The [source layer](../../reference_validator/source.py) retains the original UTF-8 text and maps parsed records to source positions. Duplicate or unparsed declarations surface as source issues. Schema normalization is confined to the lint view. Parallel workers return a result per parsed entry in source order, including failed workers.

The [provider layer](../../reference_validator/providers.py) records found, absent, failed, and skipped outcomes. It bounds requests per provider and caps attempts. In offline mode it skips every provider. The [matching rules](../../reference_validator/matching.py) require identifier confirmation and corroborating title, author, and year before allowing a proposal to be applied. Search can nominate an identifier for verification. A successful lookup can still point to a different publication or version.

The default CLI invocation reports without writing the bibliography. The report writer applies the historical `bibtex_` filename prefix before checking for collisions. JSON is versioned and keeps progress and diagnostics on standard error. Strict mode uses the report's findings and incomplete classifications.

The browser's submission check combines citation findings with local errors, DOI status, and duplicate citekeys. Citation checks compare keys in one supplied file with the input bibliography. Included `.aux` files and other bibliographies are outside that scope. A cited key that matches an entry's citekey resolves to it; aliases in `ids` fields and ambiguity detection apply only to other keys. In the browser, alias ambiguity blocks edits and suppresses coverage results while preserving independently unresolved keys. The CLI check keeps no alias owners, so it counts an ambiguous alias as defined. A read or parse error blocks edits and yields no citation findings beyond the error. The AUX reader skips lines it does not recognize, so a truncated file can pass without an error. The BCF reader rejects only XML the parser cannot read, a document type declaration, and a root other than `controlfile`. [Citation checks](../../reference_validator/citations.py)

The CLI's [live review](../../reference_validator/live.py) serves local diagnostics on loopback while metadata lookups run in the background. Interim results stay in source order and are read-only. Offline review skips all provider calls. The [review API](../../reference_validator/gui.py) exposes source locations for duplicates, provider outcomes, and validation progress. A retry reruns worker or provider failures and retains completed results.

Browser edits include the revision the client reviewed. The API rejects stale revisions and blocks edits on ambiguous source or incomplete validation. The client can queue fills across all matches or the whole bibliography. Saving the queue submits all selected eligible missing fields for one write. Existing-value conflicts and other selectable manual proposals require an explicit per-field save from a selected provider. Rejections affect only the review session. Undo of saved changes can restore a batch together. Undo of rejection returns the proposal to review.

CLI updates, GUI saves, and restores use the same writer. It checks input and destination snapshots, patches exact source spans, reparses the candidate, and atomically replaces the destination. GUI previews use the same patch and checks. The unified diff compares the candidate with the destination's current contents, or with the input when the destination is new. Confirming uses the current revision and rechecks the snapshots. The GUI advances saved state after the writer succeeds.

The draft store uses an opaque review identity derived from source and destination paths and contents and validation mode. With browser storage and Web Locks available, a lock serializes draft decisions and review edits across tabs on the same origin. A bounded history records opaque review identities and a sequence number for acknowledged edits. This lets tabs detect a stale review when its revision advances, even if the destination bytes are identical.

Reading a draft needs only browser storage, so a tab without Web Locks can still resume one into memory. Writing or clearing a draft needs both. If either is unavailable, the active tab continues in memory. A draft whose serialized form exceeds 262,144 UTF-16 code units is not saved. Resuming requires an explicit action and rechecks eligibility and proposal identity. File writes still require separate confirmation. [Draft store](../../frontend/src/drafts.ts)

## Verification

From the repository root, run the offline regression suite in an existing project environment. It exercises provider responses with fixtures, source-text preservation, GUI edit handling, strict statuses, and citation artifacts. It also fails when the option table in the [usage guide](../source/usage.md) and the CLI parser disagree on an option name or default. The manuscript test requires pdfLaTeX and Biber for end-to-end compilation and skips that check locally if either tool is unavailable. CI requires both and runs the suite with external networking disabled.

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

See the [GUI verification procedure](../rules/gui_verification.md) for startup checks. Use the [manuscript review checklist](../superpowers/plans/2026-12-20-manuscript-review.md) for queue, preview, retry, draft, and submission verification.

## Changes and distribution

Edit the Svelte and TypeScript sources in [`frontend/`](../../frontend/). From the repository root, use the same Node.js version as CI (26.5.0) and run the frontend checks and build.

```bash
cd frontend
npm ci
npm run check
npm test
npm run build
```

Commit the three deterministic build outputs, `reference_validator/review.html`, `reference_validator/review.js`, and `reference_validator/review.css`, alongside the sources. CI rebuilds and checks the tracked assets. The installed Python package serves the bundled files and requires no Node.js.

Check changes at their normal entry points and update this topic when responsibilities, write paths, or verification steps change. When a change alters an option, an exit status, a local check, the proposal fields, or a GUI control, update the matching page in [`docs/source/`](../source/) in the same change. The [docs workflow](../../.github/workflows/docs.yml) builds the Sphinx guide on pull requests and publishes it from `main`. It treats warnings as errors, so an API member that autodoc cannot find fails the build. Build the guide locally the same way.

```bash
cd docs
uv run --locked sphinx-build -W --keep-going -b html source build/html
```
