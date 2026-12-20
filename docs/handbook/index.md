---
handbook_format: markdown
catalog_schema: 1
---

# Maintainer handbook

This handbook covers the validator's current behavior and the boundaries that matter when changing it. See the [README](../../README.md) for installation and usage.

## Catalog

| Order | Role | File | Responsibility | Read or update when |
| --- | --- | --- | --- | --- |
| 1 | purpose,architecture,verification | [The validator](validator.md) | Bibliography ownership, validation and save paths, and offline verification | Entry parsing, metadata lookup, CLI or GUI behavior, persistence, or checks change |

## Semantic filemap

| Path | Responsibility | Change trigger |
| --- | --- | --- |
| [`validate_bibtex.py`](../../validate_bibtex.py), [`cli.py`](../../reference_validator/cli.py) | Public imports, command-line options, and exit codes | CLI or public API changes |
| [`validator.py`](../../reference_validator/validator.py), [`schema.py`](../../reference_validator/schema.py) | Ordered validation, local linting, and shared edit authorization | Validation or edit policy changes |
| [`source.py`](../../reference_validator/source.py) | Source spans, destination checks, and atomic replacement | Parsing or persistence changes |
| [`matching.py`](../../reference_validator/matching.py), [`providers.py`](../../reference_validator/providers.py) | Publication identity, proposal decisions, and metadata lookups | Match rules or provider behavior changes |
| [`reports.py`](../../reference_validator/reports.py), [`citations.py`](../../reference_validator/citations.py) | Text and JSON reports, strict classifications, and manuscript citekey checks | Reports or manuscript checks change |
| [`live.py`](../../reference_validator/live.py), [`gui.py`](../../reference_validator/gui.py) | Local-first review startup, validation and failed-entry retry, and revision-checked previews and edits | GUI startup, progress, or save behavior changes |
| [`frontend/`](../../frontend/), [`review.html`](../../reference_validator/review.html), [`review.js`](../../reference_validator/review.js), [`review.css`](../../reference_validator/review.css) | Svelte and TypeScript source and generated browser assets shipped with Python | Browser controls or asset build changes |
| [`drafts.ts`](../../frontend/src/drafts.ts) | Browser-local draft storage and choice matching | Draft identity, storage, or resume behavior changes |
| [`pyproject.toml`](../../pyproject.toml), [`uv.lock`](../../uv.lock) | Python distribution, command entry point, and resolved dependencies | Packaging or dependencies change |
| [`references_test.bib`](../../references_test.bib), [`comprehensive_test.bib`](../../comprehensive_test.bib) | Sample bibliographies for exercising the validator | Example inputs or coverage change |
| [`tests/`](../../tests/), [test workflow](../../.github/workflows/tests.yml) | Offline regression checks, manuscript compilation, and installed-wheel smoke checks | Runtime verification or CI changes |
| [`docs/source/`](../source/), [docs workflow](../../.github/workflows/docs.yml) | Public Sphinx guide and deployment | Published guidance or its build changes |
| [`docs/adr/`](../adr/index.md) | Design decisions and proposals | A design decision is proposed or changes |
