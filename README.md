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

# Review and save individual fields in the local browser interface
bibtex-validator references.bib --gui
```

Prefix the command with `uv run` when using a uv project. The default lookup can send identifiers or search terms derived from the bibliography to [supported providers](docs/source/sources.md). The report shows lookup outcomes separately from the decision about which publication the evidence supports.

`--update` and the GUI's bulk accept actions fill eligible missing fields on confirmed matches. Review selectable conflicts individually in the GUI. The GUI opens after validation and writes accepted edits to the input or the file specified by `--output`. See the [GUI guide](docs/source/gui.md) for review and undo behavior.

`--strict` returns 3 for findings and 4 for incomplete checks. A normal run returns 0. Operational errors return 1 and invalid options return 2. See the [usage guide](https://bet-lab.github.io/reference-validator/usage.html) for the full options, exit codes, and citation check limits.
