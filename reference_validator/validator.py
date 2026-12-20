"""Read-only validation and the shared policy for reviewed bibliography edits."""

import sys
from concurrent.futures import CancelledError, ThreadPoolExecutor, as_completed
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, RLock
from typing import Callable, Dict, List, Optional, Tuple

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
        *,
        citation_file: Optional[Path] = None,
    ):
        """Load the bibliography and protect any compiled citation file from replacement."""
        self.bib_file = Path(bib_file)
        self.output_file = Path(output_file) if output_file else self.bib_file
        self.update_bib = update_bib
        self.offline = offline
        self._compile_schemas()
        self._init_providers(delay)
        self._source = Bibliography(self.bib_file, self.output_file, citations=citation_file)
        self.db = self._source.db
        self.issues = self._source.issues
        # All proposals, including those revisited after a save, refer to the
        # initial bytes. The current output DB is only a view of accepted edits.
        self._entries = [dict(entry) for entry in self.db.entries]
        self.results: List[ValidationResult] = []
        self.applied: Dict[str, Dict[str, str]] = {}
        self._lock = RLock()
        self._validated_results: Optional[List[ValidationResult]] = None
        self._max_workers = 30

    def review_key(self) -> str:
        """Return a stable scope for review choices without waiting for live validation."""
        return self._source.review_key(offline=self.offline)

    def check_current(self) -> None:
        """Refuse a stale review if the source or expected destination changed on disk."""
        with self._lock:
            self._source.check_current()

    def lint_entry(self, entry: Dict, index: int = 0) -> ValidationResult:
        """Build the local part of one result without consulting a provider."""
        key = entry.get("ID", "")
        kind = entry.get("ENTRYTYPE", "misc")
        fields = {k: v for k, v in entry.items() if k not in ("ID", "ENTRYTYPE")}
        normalized = self.normalize_entry(BibEntry(kind, key, fields))
        lint = self.validate_entry_schema(normalized)
        dois, arxiv_ids, _ = identifiers(entry)
        result = ValidationResult(
            entry_key=key,
            entry_type=kind,
            has_doi=bool(dois),
            has_arxiv=bool(arxiv_ids),
            arxiv_id=next(iter(arxiv_ids)) if len(arxiv_ids) == 1 else None,
            normalized_entry=normalized,
            lint_messages=lint,
            original_values=dict(fields, ENTRYTYPE=kind, entrytype=kind),
        )
        if 0 <= index < len(self._entries) and entry == self._entries[index]:
            result.line = self._source.positions[index]
        return result

    def preview_results(self) -> List[ValidationResult]:
        """Return local diagnostics in source order without authorizing any changes."""
        results = []
        for index, entry in enumerate(self._entries):
            result = self.lint_entry(entry, index)
            result.decision = Decision("checking", "Checking publication metadata.")
            result._populate_legacy_fields()
            results.append(result)
        return results

    def validate_entry(self, entry: Dict, index: int = 0, total: int = 0) -> ValidationResult:
        """Lint a copy and check publication identity using the original fields."""
        result = self.lint_entry(entry, index)
        evidence = self.lookup(entry, offline=self.offline)
        result.evidence = dict(sorted(evidence.items()))
        result.decision = assess(entry, evidence)
        result._populate_legacy_fields()
        return result

    def validate_all(
        self,
        show_progress: bool = True,
        max_workers: int = 30,
        *,
        on_result: Optional[Callable[[int, ValidationResult], None]] = None,
        cancel: Optional[Event] = None,
    ) -> List[ValidationResult]:
        """Collect results in source order, optionally reporting copies as jobs finish.

        Cancellation stops queued entries and provider waits. A cancelled run raises
        CancelledError and never authorizes edits, even to its completed entries.
        """
        with self._lock:
            self._validated_results = None
            self._provider_stop = cancel
            try:
                results = self._collect_entries(show_progress, max_workers, on_result, cancel)
            finally:
                self._provider_stop = None
            # Public results are mutable for compatibility. Keep the evidence
            # and exact choices that this run actually authorized private.
            validated = deepcopy(results)
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            self._max_workers = max_workers
            self.results = results
            self._validated_results = validated
            return results

    def retry_failed(self) -> List[ValidationResult]:
        """Retry failed records of an online review using the original worker limit.

        Publish a fresh generation only after every retry finishes. Other records
        retain their evidence even if another provider attempt is still needed.
        """
        with self._lock:
            if self.offline:
                raise SourceError("Cannot retry provider lookups in offline mode.")
            previous = self._validated_snapshot()
            failed = [
                index
                for index, record in enumerate(previous)
                if record.failed or any(e.status == "failed" for e in record.evidence.values())
            ]
            if not failed:
                raise SourceError("There are no failed lookups to retry.")
            self._source.check_current()
            replacements = self._collect_entries(False, self._max_workers, None, None, failed)
            results = deepcopy(previous)
            for index, replacement in zip(failed, replacements):
                results[index] = replacement
            validated = deepcopy(results)
            self._source.check_current()
            if self._validated_snapshot() is not previous:
                raise SourceError("Validation changed during retry. Reload the review.")
            self.results = results
            self._validated_results = validated
            return results

    def _collect_entries(self, show_progress, max_workers, on_result, cancel, indices=None):
        """Keep worker completion independent of the source order used for saving."""
        total = len(self._entries)
        retain_lint = on_result is not None or indices is not None
        if indices is None:
            indices = range(total)

        def check(index):
            """Skip queued work on shutdown and keep local diagnostics on lookup errors."""
            if cancel is not None and cancel.is_set():
                raise CancelledError()
            entry = self._entries[index]
            try:
                return self.validate_entry(dict(entry), index=index, total=total)
            except Exception as exc:
                result = ValidationResult(entry["ID"], entry.get("ENTRYTYPE", "misc"))
                if retain_lint:
                    try:
                        result = self.lint_entry(entry, index)
                    except Exception:
                        # The worker itself may have failed during local lint.
                        pass
                result.failed = True
                result.errors.append(f"Validation failed: {type(exc).__name__}: {exc}")
                result._populate_legacy_fields()
                return result

        results = {}
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            jobs = {pool.submit(check, i): i for i in indices}
            for job in as_completed(jobs) if on_result is not None else jobs:
                if cancel is not None and cancel.is_set():
                    for pending in jobs:
                        pending.cancel()
                    raise CancelledError()
                index = jobs[job]
                result = job.result()
                result.line = self._source.positions[index]
                results[index] = result
                if on_result is not None:
                    on_result(index, deepcopy(result))
                if show_progress:
                    print(f"[{len(results)}/{total}] {result.entry_key}", file=sys.stderr)
        return [results[i] for i in indices]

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

    def _validated_snapshot(self) -> List[ValidationResult]:
        """Reject stale public results before using private evidence to retry or save."""
        if self.issues:
            raise SourceError("Cannot edit bibliography: " + "; ".join(self.issues))
        if self._validated_results is None or len(self.results) != len(self._entries):
            raise SourceError("Validate the complete bibliography before saving")
        if self.results != self._validated_results:
            raise SourceError("Validation results changed. Validate again before saving.")
        return self._validated_results

    def _checked_results(self) -> Dict[str, ValidationResult]:
        """Authorize edits only for a complete, unambiguous validation generation."""
        by_key = {}
        for entry, result in zip(self._entries, self._validated_snapshot()):
            key = entry["ID"]
            if result.failed or result.entry_key != key or key in by_key:
                raise SourceError(f"Incomplete or ambiguous validation for {key}")
            if any(item.status == "failed" for item in result.evidence.values()):
                raise SourceError(f"Incomplete provider lookup for {key}")
            by_key[key] = result
        return by_key

    def _pending_changes(
        self,
        accepted: Dict[str, Dict[str, str]],
        restored: Optional[Dict[str, List[str]]] = None,
    ) -> Dict[str, Dict[str, str]]:
        """Resolve authorized choices and restores under the caller's validation lock."""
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

        return pending

    def preview_changes(
        self,
        accepted: Dict[str, Dict[str, str]],
        restored: Optional[Dict[str, List[str]]] = None,
    ) -> str:
        """Return the unified diff that ``apply_changes`` would write, without writing.

        The diff compares the candidate with the destination, or with the input when
        the destination does not exist yet. It runs the same authorization, snapshot,
        and reparse checks as a save and raises an error when one of them fails.
        """
        with self._lock:
            return self._source.preview(self._pending_changes(accepted, restored))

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
            pending = self._pending_changes(accepted, restored)
            saved = self._source.apply(pending)
            self.db = saved
            self.applied = pending

    def apply_automatic(self, entry_key: Optional[str] = None) -> None:
        """Fill only confirmed missing fields, preserving individual choices."""
        with self._lock:
            results = self._checked_results()
            if entry_key is not None and entry_key not in results:
                raise SourceError(f"Unknown entry: {entry_key}")
            accepted: Dict[str, Dict[str, str]] = {}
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
