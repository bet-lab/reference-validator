"""Read-only validation and the shared policy for reviewed bibliography edits."""

import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from typing import Dict, List, Optional, Tuple

from .matching import Decision, Evidence, assess, identifiers
from .providers import ProviderMixin
from .schema import BibEntry, LintMessage, SchemaMixin
from .source import Bibliography, SourceError


@dataclass
class ValidationResult:
    """Evidence, lint findings and proposed changes at one source position."""

    entry_key: str
    entry_type: str = "misc"
    has_doi: bool = False
    doi_valid: bool = False
    has_arxiv: bool = False
    arxiv_valid: bool = False
    arxiv_id: Optional[str] = None
    normalized_entry: Optional[BibEntry] = None
    lint_messages: List[LintMessage] = field(default_factory=list)
    fields_missing: List[str] = field(default_factory=list)
    fields_updated: Dict[str, str] = field(default_factory=dict)
    fields_conflict: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    fields_identical: Dict[str, str] = field(default_factory=dict)
    fields_different: Dict[str, Tuple[str, str]] = field(default_factory=dict)
    field_sources: Dict[str, str] = field(default_factory=dict)
    all_sources_data: Dict[str, Dict] = field(default_factory=dict)
    field_source_options: Dict[str, List[str]] = field(default_factory=dict)
    original_values: Dict[str, str] = field(default_factory=dict)
    errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    evidence: Dict[str, Evidence] = field(default_factory=dict)
    decision: Decision = field(
        default_factory=lambda: Decision("unverified", "Validation incomplete")
    )
    failed: bool = False
    line: int = 0

    def _populate_legacy_fields(self):
        """Project the decision for older callers. These fields never authorize edits."""
        self.doi_valid = self.decision.doi_valid
        self.arxiv_valid = self.decision.arxiv_valid
        for message in self.lint_messages:
            description = f"[{message.code}] {message.message}"
            if message.level == "error":
                self.errors.append(description)
                if message.field and message.code.startswith("missing_"):
                    self.fields_missing.append(message.field)
            elif message.level == "warning":
                self.warnings.append(description)

        for source, evidence in self.evidence.items():
            if evidence.status == "found":
                self.all_sources_data[source] = evidence.data
        for proposal in self.decision.proposals:
            name = proposal.field
            if proposal.selectable:
                self.field_source_options.setdefault(name, []).append(proposal.source)
            if name in self.field_sources:
                continue
            self.field_sources[name] = proposal.source
            if proposal.original:
                self.fields_conflict[name] = (proposal.original, proposal.value)
            else:
                self.fields_updated[name] = proposal.value
        if self.decision.status == "confirmed":
            for source, evidence in self.evidence.items():
                if evidence.status != "found" or evidence.method not in ("doi", "arxiv", "pmid"):
                    continue
                for name, value in evidence.data.items():
                    if (
                        name not in self.field_sources
                        and value
                        and self.original_values.get(name) == value
                    ):
                        self.fields_identical[name] = value
                        self.field_sources[name] = source


class BibTeXValidator(ProviderMixin, SchemaMixin):
    """Review a fixed source snapshot and save only verified field choices."""

    def __init__(
        self,
        bib_file: str,
        output_file: Optional[str] = None,
        update_bib: bool = False,
        delay: float = 1.0,
        offline: bool = False,
    ):
        self.bib_file = Path(bib_file)
        self.output_file = Path(output_file) if output_file else self.bib_file
        self.update_bib = update_bib
        self.offline = offline
        self._compile_schemas()
        self._init_providers(delay)
        self._source = Bibliography(self.bib_file, self.output_file)
        self.db = self._source.db
        self.issues = self._source.issues
        # All proposals, including those revisited after a save, refer to the
        # initial bytes. The current output DB is only a view of accepted edits.
        self._entries = [dict(entry) for entry in self.db.entries]
        self.results: List[ValidationResult] = []
        self.applied: Dict[str, Dict[str, str]] = {}
        self._lock = RLock()
        self._validated_results: Optional[List[ValidationResult]] = None

    def validate_entry(self, entry: Dict, index: int = 0, total: int = 0) -> ValidationResult:
        """Lint a copy and check publication identity using the original fields."""
        key = entry.get("ID", "")
        kind = entry.get("ENTRYTYPE", "misc")
        fields = {k: v for k, v in entry.items() if k not in ("ID", "ENTRYTYPE")}
        normalized = self.normalize_entry(BibEntry(kind, key, fields))
        lint = self.validate_entry_schema(normalized)
        dois, arxiv_ids, _ = identifiers(entry)
        evidence = self.lookup(entry, offline=self.offline)
        result = ValidationResult(
            entry_key=key,
            entry_type=kind,
            has_doi=bool(dois),
            has_arxiv=bool(arxiv_ids),
            arxiv_id=next(iter(arxiv_ids)) if len(arxiv_ids) == 1 else None,
            normalized_entry=normalized,
            lint_messages=lint,
            original_values=dict(fields, ENTRYTYPE=kind, entrytype=kind),
            evidence=dict(sorted(evidence.items())),
            decision=assess(entry, evidence),
        )
        if 0 <= index < len(self._entries) and entry == self._entries[index]:
            result.line = self._source.positions[index]
        result._populate_legacy_fields()
        return result

    def validate_all(
        self, show_progress: bool = True, max_workers: int = 30
    ) -> List[ValidationResult]:
        """Collect one ordered result per parsed entry, including worker errors."""
        with self._lock:
            self._validated_results = None
            total = len(self._entries)
            results = []
            with ThreadPoolExecutor(max_workers=max_workers) as pool:
                jobs = [
                    pool.submit(self.validate_entry, dict(entry), index=i, total=total)
                    for i, entry in enumerate(self._entries)
                ]
                for i, job in enumerate(jobs):
                    entry = self._entries[i]
                    try:
                        result = job.result()
                    except Exception as exc:
                        result = ValidationResult(
                            entry_key=entry["ID"],
                            entry_type=entry.get("ENTRYTYPE", "misc"),
                            failed=True,
                            errors=[f"Validation failed: {type(exc).__name__}: {exc}"],
                        )
                    result.line = self._source.positions[i]
                    results.append(result)
                    if show_progress:
                        print(f"[{i + 1}/{total}] {result.entry_key}", file=sys.stderr)
            self.results = results
            # Public results are mutable for compatibility. Keep the evidence
            # and exact choices that this run actually authorized private.
            self._validated_results = deepcopy(results)
            return results

    def _review_generation(self, results):
        """Identify the run by its original records, even for a shallow list copy.

        Callers hold _lock from this check through any review state changes.
        """
        if len(results) != len(self.results) or any(
            shown is not current for shown, current in zip(results, self.results)
        ):
            return None
        if self.results != self._validated_results:
            return None
        return self._validated_results

    def _checked_results(self) -> Dict[str, ValidationResult]:
        if self.issues:
            raise SourceError("Cannot edit bibliography: " + "; ".join(self.issues))
        if self._validated_results is None or len(self.results) != len(self._entries):
            raise SourceError("Validate the complete bibliography before saving")
        if self.results != self._validated_results:
            raise SourceError("Validation results changed. Validate again before saving.")
        by_key = {}
        for entry, result in zip(self._entries, self._validated_results):
            key = entry["ID"]
            if result.failed or result.entry_key != key or key in by_key:
                raise SourceError(f"Incomplete or ambiguous validation for {key}")
            if any(item.status == "failed" for item in result.evidence.values()):
                raise SourceError(f"Incomplete provider lookup for {key}")
            by_key[key] = result
        return by_key

    def apply_changes(
        self,
        accepted: Dict[str, Dict[str, str]],
        restored: Optional[Dict[str, List[str]]] = None,
    ) -> None:
        """Accept field-to-source choices and undo earlier edits in one operation.

        An empty source selects the first proposal for that field. Populated
        fields require a single, individual selection on a confirmed work.
        """
        with self._lock:
            results = self._checked_results()
            pending = {key: values.copy() for key, values in self.applied.items()}
            for key, names in (restored or {}).items():
                for name in names:
                    if name not in pending.get(key, {}) or name in accepted.get(key, {}):
                        raise SourceError(f"Cannot restore {key}.{name}")
                    del pending[key][name]
                    if not pending[key]:
                        del pending[key]

            count = sum(len(fields) for fields in accepted.values())
            for key, fields in accepted.items():
                if key not in results or results[key].decision.status != "confirmed":
                    raise SourceError(f"No confirmed match for {key}")
                result = results[key]
                for name, source in fields.items():
                    choices = (
                        p
                        for p in result.decision.proposals
                        if p.field == name and (source == "" or p.source == source)
                    )
                    proposal = next(choices, None)
                    if not proposal or not proposal.selectable:
                        raise SourceError(f"No selectable proposal for {key}.{name}")
                    if count > 1 and (proposal.original or not proposal.automatic):
                        raise SourceError(f"Review {key}.{name} individually")
                    pending.setdefault(key, {})[name] = proposal.value

            saved = self._source.apply(pending)
            self.db = saved
            self.applied = pending

    def apply_automatic(self, entry_key: Optional[str] = None) -> None:
        """Fill only confirmed missing fields, preserving individual choices."""
        with self._lock:
            results = self._checked_results()
            if entry_key is not None and entry_key not in results:
                raise SourceError(f"Unknown entry: {entry_key}")
            accepted = {}
            for key, result in results.items():
                if entry_key is not None and key != entry_key:
                    continue
                if result.decision.status != "confirmed":
                    continue
                for proposal in result.decision.proposals:
                    name = proposal.field
                    if (
                        proposal.automatic
                        and proposal.selectable
                        and not proposal.original
                        and not result.original_values.get(name)
                        and name not in self.applied.get(key, {})
                    ):
                        accepted.setdefault(key, {}).setdefault(name, proposal.source)
            self.apply_changes(accepted)

    def save_updated_bib(self, force=False):
        """Save eligible additions when explicitly enabled or requested."""
        if self.update_bib or force:
            self.apply_automatic()

    def generate_report(self, output_file: Optional[str] = None) -> str:
        """Render the current validation report and optionally save it."""
        from .reports import generate_report

        return generate_report(self, output_file)
