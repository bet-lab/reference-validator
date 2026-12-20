# Reference integrity implementation

Keep manuscript citations intact while validating and editing a bibliography. The user approved all five stages in the design discussion on 20 December 2026 at `5d91633`. [Approved specification](../specs/2026-12-20-reference-integrity.md)

## Historical baseline

The following table describes the starting point of the approved plan, not the current implementation. See the linked handbook for current behavior.

## Baseline authority

| Role | Current authority |
| --- | --- |
| [purpose](../../handbook/validator.md#purpose-and-sources-of-truth) | The author's `.bib` file holds citekeys and local values. Pending choices live in the local browser session. |
| [architecture](../../handbook/validator.md#architecture-and-trust-boundaries) | `validate_bibtex.py` holds the shared validator, the CLI prewrite, and separate GUI save paths. |
| [verification](../../handbook/validator.md#verification) | The handbook smoke assertions check a simple CLI round trip. `.github/workflows/docs.yml` builds the guide. |

## Invariants to preserve

The author controls citekeys and local values. The default CLI leaves the bibliography untouched and may use online lookups. Browser review runs locally.

## Rationale and constraints

Providers supply evidence about the work. Patch the original source because regeneration loses text the parser cannot represent. Gate writes on source coverage and match evidence before enabling them in either interface. [Maintainer handbook](../../handbook/validator.md#architecture-and-trust-boundaries)

## Conflicts and unknowns

Correct the public `--no-cache` and `validate_file()` examples against the implemented CLI and API. The baseline smoke test does not establish match accuracy or preservation across BibTeX dialects. Keep edits with uncertain boundaries disabled and exercise supported syntax offline.

## 1. Contain destructive writes

- [x] Step 1: Add offline regressions in `tests/test_containment.py` for bad options, report aliases, and worker failure. Run `python -m unittest discover -s tests -p test_containment.py` and reproduce the baseline failures.
- [x] Step 2: Validate effective paths and options in `validate_bibtex.py`, remove startup prewrites, gate write routes, and count worker errors. Repeat the containment tests. Expected results are unchanged source and destination bytes on refusal and one result per worker input, in order.

Commit point: immediate safeguards and their regressions.

## 2. Confirm the cited work

- [x] Step 1: Add stubbed cases in `tests/test_matching.py` for unrelated search hits, timeouts, competing matches, distinct editions, and confirmed identifiers. Expected outcomes distinguish provider errors, absent records, and reviewable candidates.
- [x] Step 2: Implement provider outcomes in `reference_validator/providers.py` and match decisions in `reference_validator/matching.py`. Verify deterministic proposals and automatic eligibility only for missing fields on confirmed works.

Commit point: provider and matching decisions with offline fixtures.

## 3. Patch accepted edits

- [x] Step 1: Exercise source indexing and patching in `reference_validator/source.py` and `tests/test_source.py`. Assert exact bytes outside edits and refusal for duplicate keys, uncertain boundaries, stale writes, and write failures.
- [x] Step 2: Route CLI and GUI application through the same operation. Verify that individual confirmed choices apply once and bulk acceptance leaves conflicts untouched. Check that failed saves preserve disk and session state.

Commit point: shared persistence and its entry-point regressions.

## 4. Extract and install the core

- [x] Step 1: Extract runtime responsibilities into `reference_validator/{validator,gui,cli,reports}.py`. Keep the `validate_bibtex.py` shim, the console script, and `docs/source/api.rst` working. Verify provider concurrency limits, retry behavior, and stable ordering with synthetic responses.
- [x] Step 2: Build a wheel from `pyproject.toml`, install it in a clean environment, and exercise the installed command, script, Python imports, and Sphinx API. Expected results are working entry points from outside the repository and a successful docs build.

Commit point: package extraction and compatibility verification.

## 5. Check manuscripts offline

- [x] Step 1: Add offline lookup state, versioned JSON, strict exit codes, and citation checks for `.aux` and `.bcf` in `reference_validator/{cli,reports,citations}.py`. Exercise the normal CLI with network disabled. Verify stable JSON, stderr progress, and distinct findings and incomplete-check exits.
- [x] Step 2: Add `tests/test_manuscript.py` and `.github/workflows/tests.yml`. Compile the two-citation fixture from clean directories before and after `--offline --update` using pdfLaTeX, Biber, and two final pdfLaTeX passes. Require both citekeys in `.bbl`, no undefined-citation warnings, and byte preservation on repeated updates.
- [x] Step 3: Update the current behavior in `docs/handbook/` and synchronize public CLI and API examples in `README.md` and `docs/source/`.
- Independent review of the final commit is a standing requirement before opening or merging a PR; repeat if the commit changes. Reviews are tracked separately.

Commit point: manuscript features, CI, and current user and maintainer guidance.

## Verification record

- Reproduce the offline regression suite with `uv run --offline --no-sync python -m unittest discover -s tests`. Wheel installs were checked in clean environments on Python 3.8 and 3.11.
- `REFERENCE_VALIDATOR_REQUIRE_TEX=1 .venv/bin/python -m unittest discover -s tests -p test_manuscript.py -v` compiles the fixture and checks the generated `.aux` and `.bcf` through the offline JSON CLI, including a missing key against a separate bibliography.
