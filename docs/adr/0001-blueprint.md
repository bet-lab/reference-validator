# ADR-0001: Share validation and change application in one Python package

| Field | Value |
| --- | --- |
| Number | ADR-0001 |
| Status | Approved |
| Date | 2026-12-20 |

## Context

A bibliography connects manuscript citekeys to reference records and contains author-maintained fields and formatting. The existing CLI and GUI share a validator but apply changes through several paths, some of which filter fields or rewrite the bibliography before validation is complete. Search results can feed suggestions before the work's identity is established. These behaviors put local edits and the accuracy of references at risk. [Current behavior](../handbook/validator.md#architecture-and-trust-boundaries)

## Decision

Keep one local Python package with shared validation and change application for the CLI and GUI. Have validation produce reviewable proposals that carry evidence for the identified work. Require sufficient evidence of the match before enrichment is eligible for application. Keep the `.bib` file as the author's bibliography, using its citekeys for manuscript links. Apply only authorized field changes and preserve the surrounding source text, including comments and fields the validator does not interpret.

## Trade-offs

Shared rules let one set of fixtures check decisions across both interfaces. Preserving source text and protecting against a stale edit require extra work at the file boundary. Requiring match evidence reduces how much automation can safely apply when providers return incomplete results.

## Alternatives

| Alternative | Trade-off |
| --- | --- |
| Split the existing module and keep its separate write paths | A smaller code move leaves entry handling and write safety to each path. |
| Regenerate the entire bibliography from normalized records | Serialization is simpler, with formatting and unrecognized content exposed to round-trip loss. |
| Run a standalone metadata and editing service | A service enables remote clients and introduces deployment, shared state, and operational work for a local writing tool. |

## Consequences

The CLI and GUI now use the same validation and change application in the Python package. The writer preserves source text outside approved edits and rejects stale saves. The offline suite exercises shared decisions, field acceptance, source preservation, and failed saves. Its LaTeX regression compiles a manuscript before and after an update and checks that both citekeys remain in the bibliography.

The [reference integrity proposal](../superpowers/specs/2026-12-20-reference-integrity.md) outlines the rollout and regression checks.
