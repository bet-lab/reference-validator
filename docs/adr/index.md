# Architecture decisions

The linked records own their status and scope. Proposals take effect after approval and implementation where required. See the [maintainer handbook](../handbook/index.md) for current behavior.

| Record | Title | Decision summary | Record status | Change target and scope | Approved follow-up |
| --- | --- | --- | --- | --- | --- |
| [ADR-0001](0001-blueprint.md) | Share validation and change application in one Python package | Keep one local package with shared rules for evidence, proposals, and safe bibliography edits across the CLI and GUI. | Approved | CLI and GUI validation, source handling, and edits | [Reference integrity implementation](../superpowers/plans/2026-12-20-reference-integrity.md) |
