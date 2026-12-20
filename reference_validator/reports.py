"""Render ordered validation results and safely write legacy report paths."""

import json
from dataclasses import asdict
from pathlib import Path
from typing import Optional

from .citations import CitationCheck
from .source import atomic_report, check_paths

__all__ = ["effective_report_path", "generate_report", "report_data", "render_report"]


def effective_report_path(output_file: Path) -> Path:
    """Apply the historical bibtex_ prefix to the filename only."""
    if not output_file.name:
        raise ValueError("Report path must name a file")
    if output_file.name.startswith("bibtex_"):
        return output_file
    return output_file.with_name("bibtex_" + output_file.name)


def _entry_data(result, applied):
    """Project a validation result into fields shared by the report formats."""
    decision = result.decision
    lint_descriptions = {f"[{message.code}] {message.message}" for message in result.lint_messages}
    return {
        "key": result.entry_key,
        "entry_type": result.entry_type,
        "line": result.line,
        "failed": result.failed,
        "has_doi": result.has_doi,
        "doi_valid": result.doi_valid,
        "has_arxiv": result.has_arxiv,
        "arxiv_valid": result.arxiv_valid,
        "arxiv_id": result.arxiv_id,
        "decision": {"status": decision.status, "reason": decision.reason} if decision else None,
        "evidence": {
            source: {
                "status": evidence.status,
                "reason": evidence.reason,
                "method": evidence.method,
                "identifier": evidence.identifier,
                "data": evidence.data,
                "alternatives": evidence.alternatives,
            }
            for source, evidence in sorted(result.evidence.items())
        },
        "proposals": [asdict(proposal) for proposal in decision.proposals] if decision else [],
        "applied": applied,
        "fields_missing": result.fields_missing,
        "fields_updated": result.fields_updated,
        "fields_conflict": result.fields_conflict,
        "fields_different": result.fields_different,
        "field_sources": result.field_sources,
        "field_source_options": result.field_source_options,
        "lint_messages": [asdict(message) for message in result.lint_messages],
        "warnings": [warning for warning in result.warnings if warning not in lint_descriptions],
        "errors": [error for error in result.errors if error not in lint_descriptions],
    }


def report_data(validator, citations: Optional[CitationCheck] = None) -> dict:
    """Build the versioned report and classify strict-mode outcomes."""
    entries = [
        _entry_data(result, validator.applied.get(result.entry_key, {}))
        for result in validator.results
    ]
    issues = list(validator.issues)
    worker_failures = sum(entry["failed"] for entry in entries)
    provider_failures = sum(
        evidence["status"] == "failed"
        for entry in entries
        for evidence in entry["evidence"].values()
    )
    findings = any(
        entry["fields_missing"]
        or entry["fields_conflict"]
        or entry["warnings"]
        or entry["errors"]
        or any(not proposal["automatic"] for proposal in entry["proposals"])
        or any(message["level"] in ("error", "warning") for message in entry["lint_messages"])
        or (
            entry["decision"]
            and entry["decision"]["status"] in ("review", "unverified", "mismatch")
        )
        for entry in entries
    )
    return {
        "schema_version": 1,
        "file": str(validator.bib_file),
        "summary": {
            "total_entries": len(entries),
            "entries_with_doi": sum(entry["has_doi"] for entry in entries),
            "valid_doi": sum(entry["doi_valid"] for entry in entries),
            "entries_with_arxiv": sum(entry["has_arxiv"] for entry in entries),
            "valid_arxiv": sum(entry["arxiv_valid"] for entry in entries),
            "entries_with_conflicts": sum(bool(entry["fields_conflict"]) for entry in entries),
            "entries_with_updates": sum(bool(entry["fields_updated"]) for entry in entries),
            "entries_with_missing": sum(bool(entry["fields_missing"]) for entry in entries),
            "worker_failures": worker_failures,
            "provider_failures": provider_failures,
        },
        "issues": issues,
        "entries": entries,
        "citations": asdict(citations) if citations else None,
        "has_findings": bool(findings or (citations and citations.undefined)),
        "incomplete": bool(
            issues or worker_failures or provider_failures or (citations and citations.error)
        ),
    }


def _text_entry(entry):
    """Yield a citekey heading and the available findings and review rationale."""
    line = f" (line {entry['line']})" if entry["line"] else ""
    yield f"[{entry['key']}]{line}"
    if entry["failed"]:
        yield "  Validation failed."
    for label, present, valid in (
        ("DOI", entry["has_doi"], entry["doi_valid"]),
        ("arXiv", entry["has_arxiv"], entry["arxiv_valid"]),
    ):
        status = "Valid" if valid else "Provided" if present else "Not provided"
        yield f"  {label}: {status}"
    if entry["decision"]:
        decision = entry["decision"]
        yield f"  Decision: {decision['status']} — {decision['reason']}"
    for source, evidence in entry["evidence"].items():
        reason = f" — {evidence['reason']}" if evidence["reason"] else ""
        yield f"  {source}: {evidence['status']}{reason}"
    if entry["fields_missing"]:
        yield f"  Missing Fields: {', '.join(entry['fields_missing'])}"
    proposed_fields = {proposal["field"] for proposal in entry["proposals"]}
    for label, fields in (
        ("Field Conflict", entry["fields_conflict"]),
        ("Suggested Update", entry["fields_updated"]),
        ("Minor Difference", entry["fields_different"]),
    ):
        for name, values in sorted(fields.items()):
            if name not in proposed_fields:
                source = entry["field_sources"].get(name, "unknown source")
                detail = repr(values)
                if isinstance(values, (tuple, list)) and len(values) == 2:
                    detail = f"{values[0]!r} -> {values[1]!r}"
                yield f"  {label} for {name} ({source}): {detail}"
    for proposal in entry["proposals"]:
        if proposal["automatic"]:
            action = "automatic fill"
        else:
            action = "selectable" if proposal["selectable"] else "review"
        yield (
            f"  {proposal['field']}: {proposal['original']!r} -> {proposal['value']!r} "
            f"({proposal['source']}, {action}) — {proposal['reason']}"
        )
    for name, sources in sorted(entry["field_source_options"].items()):
        yield f"  Sources for {name}: {', '.join(sorted(set(sources)))}"
    for name, value in sorted(entry["applied"].items()):
        yield f"  Applied {name}: {value}"
    for message in entry["lint_messages"]:
        yield f"  {message['level'].capitalize()} [{message['code']}]: {message['message']}"
    for error in entry["errors"]:
        yield f"  Error: {error}"
    for warning in entry["warnings"]:
        yield f"  Warning: {warning}"
    yield ""


def render_report(data: dict, *, json_format: bool = False) -> str:
    """Render one ordered report with a trailing newline."""
    if json_format:
        return json.dumps(data, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False) + "\n"

    lines = ["BibTeX Validation Report", f"File: {data['file']}", "", "SUMMARY"]
    for label, key in (
        ("Total entries", "total_entries"),
        ("Entries with DOI", "entries_with_doi"),
        ("Valid DOI", "valid_doi"),
        ("Entries with arXiv ID", "entries_with_arxiv"),
        ("Valid arXiv", "valid_arxiv"),
        ("Entries with field conflicts", "entries_with_conflicts"),
        ("Entries with suggested updates", "entries_with_updates"),
        ("Entries with missing fields", "entries_with_missing"),
        ("Worker failures", "worker_failures"),
        ("Provider failures", "provider_failures"),
    ):
        lines.append(f"{label}: {data['summary'][key]}")
    if data["issues"]:
        lines.extend(["", "SOURCE ISSUES"])
        lines.extend(f"{number}. {issue}" for number, issue in enumerate(data["issues"], 1))
    if data["citations"]:
        citations = data["citations"]
        lines.extend(["", f"CITATIONS: {citations['path']}"])
        if citations["error"]:
            lines.append(f"Citation check incomplete: {citations['error']}")
        else:
            lines.append(f"Explicit citekeys checked: {len(citations['keys'])}")
            if citations["undefined"]:
                lines.append("Undefined citations: " + ", ".join(citations["undefined"]))
            else:
                lines.append("Undefined citations: none")
    lines.extend(["", "DETAILED RESULTS", ""])
    for entry in data["entries"]:
        lines.extend(_text_entry(entry))
    return "\n".join(lines)


def generate_report(validator, output_file: Optional[str] = None) -> str:
    """Return the text report and optionally replace a checked, prefixed report file."""
    report = render_report(report_data(validator))
    if output_file is not None:
        path = effective_report_path(Path(output_file))
        source = Path(validator.bib_file)
        output = getattr(validator, "output_file", None)
        check_paths(source, Path(output) if output and Path(output) != source else None, path)
        atomic_report(path, report)
    return report
