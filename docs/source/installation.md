# Installation

Install BibTeX Validator as a standalone command or add it to the Python environment you use for your manuscript. The package declares Python 3.8 or later and uses the 1.x series of `bibtexparser`. The development and documentation workflows run on Python 3.11.

## For Users (Integration)

### Using `uv tool`

Run the command once with [uv](https://github.com/astral-sh/uv).

```bash
uv tool run --from git+https://github.com/bet-lab/reference-validator.git bibtex-validator references.bib --gui
```

Install the command for repeated use.

```bash
uv tool install git+https://github.com/bet-lab/reference-validator.git
bibtex-validator references.bib --gui
```

### Installing in an Existing Environment

For a project managed by uv, add the dependency and run the command inside the project.

```bash
uv add git+https://github.com/bet-lab/reference-validator.git
uv run bibtex-validator references.bib
```

To install into an active Python environment with pip, run the following.

```bash
python -m pip install git+https://github.com/bet-lab/reference-validator.git
bibtex-validator references.bib
```

## For Developers (Contribution)

```bash
git clone https://github.com/bet-lab/reference-validator.git
cd reference-validator
uv sync --locked
uv run bibtex-validator references_test.bib --gui
```

See the [usage guide](usage.md) for command-line and Python examples.
