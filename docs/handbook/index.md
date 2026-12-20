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
| [`validate_bibtex.py`](../../validate_bibtex.py) | Entry point, validation rules, provider calls, and browser review | Runtime behavior changes |
| [`pyproject.toml`](../../pyproject.toml), [`uv.lock`](../../uv.lock) | Python distribution, command entry point, and resolved dependencies | Packaging or dependencies change |
| [`references_test.bib`](../../references_test.bib), [`comprehensive_test.bib`](../../comprehensive_test.bib) | Sample bibliographies for exercising the validator | Example inputs or coverage change |
| [`docs/source/`](../source/), [docs workflow](../../.github/workflows/docs.yml) | Public Sphinx guide and deployment | Published guidance or its build changes |
| [`docs/adr/`](../adr/index.md) | Design decisions and proposals | A design decision is proposed or changes |
