# Keep citations intact when updating a bibliography

**Approved · 20 December 2026**. The user approved implementation of all five stages and multi-model verification in the design discussion at `5d91633`. See the [implementation checklist](../plans/2026-12-20-reference-integrity.md).

An offline test manuscript cited `paper` and `site`. Both appeared in the compiled bibliography. Running `--update --workers 1` dropped the `@online` record for `site`. The validator, pdfLaTeX and Biber all exited successfully. Only `paper` remained in the rebuilt `.bbl`, and LaTeX warned that `site` was undefined.

Authors should be able to check a bibliography, review the evidence for a correction, apply selected fields and recompile without losing a citation or silently switching publications. Success means every input record is accounted for, zero changes outside authorized edits and zero automatic matches to unrelated works in the regression suite.

## Current authority and state

| Role and handbook path | Authority | Observed behavior |
| --- | --- | --- |
| [purpose](../../handbook/validator.md#purpose-and-sources-of-truth) | The author's `.bib` file | Citekeys link manuscript citations to local records. Pending GUI choices live in memory. |
| [architecture](../../handbook/validator.md#architecture-and-trust-boundaries) | [Runtime module](../../../validate_bibtex.py) | Both interfaces share validation. CLI updates rewrite before validation finishes. GUI save, bulk accept and restore follow different paths. |
| [verification](../../handbook/validator.md#verification) | Handbook smoke assertions and [docs workflow](../../../.github/workflows/docs.yml) | The manual check covers a simple CLI round trip. CI builds the guide. |

### Invariants to preserve

The author controls citekeys and local values. Default CLI validation leaves the bibliography untouched, although lookups can use the network. Browser review runs locally.

### Rationale and constraints

As the [architecture section](../../handbook/validator.md#architecture-and-trust-boundaries) explains, providers supply evidence and parsing can omit entries. Regenerating a file from parsed records loses text the parser cannot represent. Splitting the module first would preserve divergent save behavior. Follow the proposed [shared policy in ADR-0001](../../adr/0001-blueprint.md#decision) incrementally, accepting fewer automatic edits and more review.

### Conflicts and unknowns

The [usage guide](../../source/usage.md) lists `--no-cache` and `validate_file()`. Neither exists in the runtime module. Correct and exercise those examples with the first release. The [verification procedure](../../handbook/validator.md#verification) establishes neither real-world match accuracy nor safe editing across BibTeX dialects. Keep unsupported edits disabled until fixtures demonstrate preservation.

## Delivery sequence

### 1. Prevent destructive writes immediately

Start in the existing module. Validate options and effective paths, including report prefixes, before opening destinations. Reject report collisions with input or output and refuse aliases through symlinks or hard links. Allow in-place editing only by explicit request. Remove the preliminary rewrite, including on GUI startup. Keep validation read-only by default.

Immediately block unverified automatic enrichment and bulk acceptance of conflicts. Until the checks in stages 2 and 3 pass, refuse unsafe saves with a reason and keep reporting available.

Track entries by source position. Report duplicate keys, unparsed regions and worker failures in input order. Block writes on ambiguous targets or incomplete processing. Add offline CI checks for these failures before restoring editing.

### 2. Decide which publication the evidence supports

Separate DOI resolution from matching the cited work. Record each provider's response as found, absent, failed or skipped. Keep timeouts distinct from negative answers. Treat title searches as candidates. Require identifier confirmation and corroborating title, author and year evidence for automatic enrichment. Contradictions, insufficient evidence and multiple plausible matches require review. Keep preprints and published versions distinct.

Show each proposed field's original value, candidate, source and match rationale. Both `--update` and bulk acceptance may only fill missing fields on confirmed, unambiguous records. Never automatically replace populated identity fields or accept conflicts in bulk. Require an explicit per-field choice for conflicting values on a confirmed work.

### 3. Apply only the accepted edits

Route CLI updates, individual GUI saves, bulk actions and restores through one operation. Bind proposals to the original bytes and destination state. Patch verified source spans, preserving LaTeX braces, comments, `@string`, unknown types and fields. Refuse edits where boundaries are uncertain. Write a sibling temporary file, check the diff and reparse, recheck for external edits, then replace atomically. Require a fresh review if either file changed. Refuse a save if atomic replacement is unavailable. Advance GUI state only after success.

### 4. Extract the tested core

Move source handling, provider calls and decision rules behind small interfaces within one package. Preserve the [console entry point](../../../pyproject.toml), script invocation, `validate_bibtex` imports and [Sphinx API](../../source/api.rst). Install the wheel in a clean environment and exercise each path. Bound concurrent requests per provider, honor retry delays and cap retries. Verify stable output under reordered responses with a simulated clock.

### 5. Support manuscript checks

Let authors opt into offline linting with no outbound requests and all lookups marked skipped. Offer versioned JSON and strict exit behavior as separate opt-ins. Send progress to standard error in JSON mode. Give actionable findings and incomplete checks distinct nonzero statuses in strict mode. Preserve the default text workflow.

Later, optionally compare keys in supplied `.aux` or `.bcf` files with the bibliography to flag undefined citations. Defer TeX source interpretation, automatic rekeying, library synchronization and new metadata services.

## Offline regression matrix

These observations use disposable synthetic inputs, stubbed lookups and repository examples. Their frequency in real bibliographies is unknown. Run the corresponding checks in CI with external requests blocked.

| Case | Observed failure | Required result |
| --- | --- | --- |
| `--update --workers 0` | Lost `@online` and `mytag` before failure | Fail without writing |
| `--report bibtex_paper.bib` with same-named input | Replaced input without `--update` | Reject direct and aliased collisions |
| [Sample bibliography](../../../references_test.bib) | Shared save dropped 11 fields across 7 of 13 parsed entries | Preserve all untouched bytes, including on a second run |
| Two entries, one worker exception | Report counted one | Count both and identify the failure |
| Unrelated title hit, two empty registries | DOI marked valid, title and DOI saved | No confirmed match or write |
| Three timeouts | Reported invalid or missing DOI | Report lookup failure |
| GUI bulk accept | Replaced 2025 with 1980 | Keep 2025 pending individual review |

Assert that duplicate keys, ambiguous versions, stale edits and interrupted saves leave the source untouched. Verify that both interfaces fill a missing field exactly once on a confirmed match. Build the two-citation fixture from clean directories before and after updating with pdfLaTeX, Biber and two further pdfLaTeX passes. Require both keys in the `.bbl` and no final undefined citations.

Release each stage only after its checks pass. If a preservation or matching check regresses, disable affected writes, retain read-only reports and revert the failing change.
