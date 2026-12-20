# Reference Validator

Check BibTeX references against academic metadata, review proposed corrections, and update selected fields while preserving citekeys and untouched source text. Validation is read-only by default. Use `--offline` to lint the bibliography without contacting metadata providers.

## Installation

Install with [uv](https://github.com/astral-sh/uv) as a standalone command.

```bash
uv tool install git+https://github.com/bet-lab/reference-validator.git
bibtex-validator references.bib --gui
```

To add the validator to an existing uv project, run these commands from that project.

```bash
uv add git+https://github.com/bet-lab/reference-validator.git
uv run bibtex-validator references.bib
```

To work on the validator itself, clone the repository and install the locked dependencies.

```bash
git clone https://github.com/bet-lab/reference-validator.git
cd reference-validator
uv sync --locked
uv run bibtex-validator references_test.bib --gui
```

## Usage

```bash
# Validate and print a text report
bibtex-validator references.bib

# Fill eligible missing fields in place
bibtex-validator references.bib --update

# Save an updated copy
bibtex-validator references.bib --update --output references_enriched.bib

# Save a text report as bibtex_validation_report.txt
bibtex-validator references.bib --report validation_report.txt

# Lint locally and check citekeys from a compiled LaTeX manuscript
bibtex-validator references.bib --offline --json --strict --citations manuscript.aux

# Review references and compiled manuscript citations in the browser
bibtex-validator references.bib --gui --citations manuscript.bcf
```

Prefix the command with `uv run` when using a uv project. The default lookup can send identifiers or search terms derived from the bibliography to [supported providers](docs/source/sources.md). The report shows lookup outcomes separately from the decision about which publication the evidence supports.

The GUI opens as soon as local diagnostics are ready and shows progress as metadata checks run in the background. Use `--offline --gui` to review local findings with provider checks marked skipped. The Python installation includes the browser assets and requires no Node.js. See the [GUI guide](docs/source/gui.md).

`--update` fills eligible missing fields on confirmed matches. In the GUI, queue fills across filtered results or the entire bibliography. Review the BibTeX diff and confirm the exact destination before saving the queue or an individual field. The GUI writes to the input bibliography or the destination set by `--output`. If you return to the same browser and review, you can resume matching draft choices before deciding what to save.

`--strict` returns 3 for findings and 4 for incomplete checks. A normal run returns 0. Operational errors return 1 and invalid options return 2. See the [usage guide](https://bet-lab.github.io/reference-validator/usage.html) for the full options, exit codes, and citation check limits.
