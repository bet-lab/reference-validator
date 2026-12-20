"""Local, offline-capable review of a single validation run."""

import hashlib
import json
import sys
import threading
import webbrowser
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple
from uuid import uuid4

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .matching import Decision, normalize_doi, valid_doi

_GROUPS = ("fields_updated", "fields_conflict", "fields_different", "fields_identical")
_SAVE_FIELDS = {"entry_key", "accepted_fields", "rejected_fields", "selected_sources"}
_POST_FIELDS = {
    "/api/accept": _SAVE_FIELDS,
    "/api/save": _SAVE_FIELDS,
    "/api/restore": {"entry_key", "field"},
    "/api/accept_all": {"entry_key"},
    "/api/accept_all_global": set(),
    "/api/reject_all_global": set(),
    "/api/batch": {"changes"},
    "/api/preview": _SAVE_FIELDS | {"changes", "restores"},
    "/api/undo": {"restores"},
    "/api/resume": {"rejected"},
    "/api/retry": set(),
}
_REVISION_REQUIRED = {"/api/batch", "/api/preview", "/api/undo", "/api/resume", "/api/retry"}
_NO_CACHE = {"Cache-Control": "no-store"}
_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
    "frame-ancestors 'none'; base-uri 'none'"
)


def _asset(name: str, media_type: str) -> Response:
    """Return a fixed package resource, independent of any bibliography or request data."""
    return Response(
        Path(__file__).with_name(name).read_bytes(),
        media_type=media_type,
        headers={**_NO_CACHE, "Content-Security-Policy": _CSP},
    )


def _choices(result) -> Dict[str, List[dict]]:
    """Only proposals authorize edits. Old reports can still be inspected."""
    decision: Optional[Decision] = getattr(result, "decision", None)
    fields: Dict[str, List[dict]] = {}
    confirmed = decision is not None and decision.status == "confirmed"
    for proposal in decision.proposals if decision else ():
        selectable = confirmed and proposal.selectable
        fields.setdefault(proposal.field, []).append(
            {
                "original": proposal.original,
                "value": proposal.value,
                "source": proposal.source,
                "reason": proposal.reason,
                "selectable": selectable,
                "automatic": selectable and proposal.automatic and not proposal.original,
            }
        )

    for group in _GROUPS[:3]:
        for field, change in getattr(result, group, {}).items():
            if field in fields:
                continue
            if isinstance(change, (tuple, list)) and len(change) == 2:
                old, new = change
            else:
                old, new = getattr(result, "original_values", {}).get(field, ""), change
            fields[field] = [
                {
                    "original": old,
                    "value": new,
                    "source": getattr(result, "field_sources", {}).get(field, ""),
                    "reason": "No verified proposal for this field.",
                    "selectable": False,
                    "automatic": False,
                }
            ]
    return fields


def _group(result, field, option):
    if field in getattr(result, "fields_different", {}):
        return "fields_different"
    if option["original"] or field in getattr(result, "fields_conflict", {}):
        return "fields_conflict"
    return "fields_updated"


def _failed(result) -> bool:
    """Both a failed worker and a failed provider make the review incomplete."""
    return getattr(result, "failed", False) or any(
        e.status == "failed" for e in getattr(result, "evidence", {}).values()
    )


def _messages(result, current_lint) -> List[str]:
    """Keep worker diagnostics, replacing the original lint projection after a save."""
    old = {
        text
        for lint in getattr(result, "lint_messages", ())
        for text in (lint.message, f"[{lint.code}] {lint.message}")
    }
    messages = [
        text
        for text in (*getattr(result, "errors", ()), *getattr(result, "warnings", ()))
        if text not in old
    ]
    messages.extend(f"[{lint.code}] {lint.message}" for lint in current_lint)
    return list(dict.fromkeys(messages))


def _unique_object(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("Duplicate JSON key")
    return data


async def _payload(request: Request) -> dict:
    """Read one local command, rejecting duplicate keys and unrecognized properties."""
    origin = request.headers.get("origin")
    if (origin and origin != str(request.base_url).rstrip("/")) or (
        request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "Use the local review page to make changes.")
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > 8 * 1024 * 1024:
            raise HTTPException(413, "Review request is too large.")
        raw.extend(chunk)
    try:
        data = json.loads(raw or b"{}", object_pairs_hook=_unique_object)
    except (ValueError, RecursionError) as error:
        raise HTTPException(400, "Invalid or ambiguous JSON.") from error
    path = request.scope["route"].path
    allowed = _POST_FIELDS.get(path)
    if allowed is None or not isinstance(data, dict) or data.keys() - allowed - {"revision"}:
        raise HTTPException(400, "Unexpected request data.")
    if (
        path == "/api/preview"
        and data.keys() & {"changes", "restores"}
        and len(data.keys() - {"revision"}) != 1
    ):
        raise HTTPException(400, "Preview one command at a time.")
    return data


def _targets(items, attribute: str = "") -> Dict[str, Dict[str, str]]:
    """Group unique field targets with their required source or draft signature."""
    if not isinstance(items, list) or not items:
        raise HTTPException(400, "Choose at least one field.")
    required = {"entry_key", "field"}
    if attribute:
        required.add(attribute)
    changes: Dict[str, Dict[str, str]] = {}
    for item in items:
        if (
            not isinstance(item, dict)
            or item.keys() != required
            or not all(isinstance(value, str) and value for value in item.values())
        ):
            raise HTTPException(400, "Incomplete or unexpected field selection.")
        selected = changes.setdefault(item["entry_key"], {})
        if item["field"] in selected:
            raise HTTPException(400, "Choose each field once.")
        selected[item["field"]] = item.get(attribute, "")
    return changes


def _signature(key: str, field: str, choices: list) -> str:
    """Invalidate a draft field when any value, source or eligibility changes."""
    encoded = json.dumps([key, field, choices], sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _fields(data, name):
    fields = data.get(name, [])
    if not isinstance(fields, list) or not all(isinstance(f, str) and f for f in fields):
        raise HTTPException(400, f"{name} must be a list of field names.")
    if len(set(fields)) != len(fields):
        raise HTTPException(400, f"Duplicate field in {name}.")
    return fields


def _apply(operation, *args):
    """Translate the validator's stale snapshot and filesystem errors for local clients."""
    try:
        return operation(*args)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    except OSError as error:
        raise HTTPException(500, f"Cannot access the bibliography. {error}") from error


class _Review:
    """A single validation generation and its browser-facing, source-ordered rows."""

    def __init__(self, validator, results, progress, citations):
        """Freeze a report and check edit prerequisites without blocking progress reads."""
        self.db = validator.db
        self.reviewed = tuple(results)
        self.legacy = all(getattr(r, "decision", None) is None for r in self.reviewed)
        self.generation = None
        if progress is None and not self.legacy:
            with validator._lock:
                self.generation = validator._review_generation(self.reviewed)
        # Keep the displayed report stable even if a caller edits public results.
        self.results = deepcopy(
            self.generation if self.generation is not None else list(self.reviewed)
        )
        self.by_key = {r.entry_key: r for r in self.results}
        self.issues: List[str] = list(getattr(validator, "issues", ()))
        if citations and citations.get("error"):
            self.issues.append(
                f"Check manuscript citations and reopen review. {citations['error']}"
            )
        counts = Counter(entry["ID"] for entry in self.db.entries)
        self.duplicates = {key for key, count in counts.items() if count > 1}
        repeated = Counter(r.entry_key for r in self.results)
        self.duplicates.update(k for k, n in repeated.items() if n > 1)
        self.options = {
            key: {} if key in self.duplicates else _choices(r) for key, r in self.by_key.items()
        }
        self.signatures = {
            key: {
                field: _signature(key, field, choices)
                for field, choices in options.items()
                if any(choice["selectable"] for choice in choices)
            }
            for key, options in self.options.items()
        }
        if self.duplicates:
            self.issues.append("Duplicate citekeys: " + ", ".join(sorted(self.duplicates)))
        if progress is not None and progress.get("error"):
            self.issues.append(progress["error"])
        elif progress is None and counts.keys() != self.by_key.keys():
            self.issues.append("Validation is incomplete. Reopen the review before editing.")
        elif progress is None and not self.legacy and self.generation is None:
            self.issues.append("This review does not match the validated bibliography.")

        failed = any(map(_failed, self.results))
        self.retrying = False
        self.retryable = (
            failed and self.generation is not None and not validator.offline and not self.issues
        )
        if self.retryable:
            self.issues.append("Retry failed checks before editing.")
        elif failed and not self.issues:
            self.issues.append("Validation is incomplete. Check failed entries before editing.")

    def check_generation(self, validator):
        """Under the validator lock, verify the report and exact database reviewed."""
        if self.generation is None:
            raise HTTPException(409, "This review does not match the validated bibliography.")
        if (
            validator.db is not self.db
            or self.generation is not validator._review_generation(self.reviewed)
            or self.results != self.generation
        ):
            raise HTTPException(409, "Validation changed. Open a new review.")


def create_gui_app(
    validator,
    results,
    *,
    progress: Optional[dict] = None,
    require_revision: bool = False,
    citations: Optional[dict] = None,
) -> FastAPI:
    """Review a bibliography and optional manuscript checks, allowing failed lookups to retry.

    Progress snapshots never wait for validation. Live clients must send the revision
    they saw. Static callers can omit it on pre-existing single-review routes.
    """
    app = FastAPI(title="BibTeX Validator", openapi_url=None)
    app.state.validator = validator
    revision = uuid4().hex
    review_lock = threading.RLock()
    storage_key = validator.review_key()
    destination = str(validator.output_file.absolute())
    in_place = validator.output_file == validator.bib_file
    review = _Review(validator, results, progress, citations)
    app.state.results = review.results
    # /accept stages a preview only. /save always requires an explicit field list.
    staged = app.state.accepted_changes = {}
    rejected: Set[Tuple[str, str]] = set()
    applied_sources: Dict[Tuple[str, str], str] = {}
    # Writes preserve order but replace the database, so retain indices only.
    positions = {entry["ID"]: i for i, entry in enumerate(validator.db.entries)}

    async def command(request: Request):
        """Refuse edits to snapshots before inspecting any request payload."""
        if progress is not None:
            raise HTTPException(409, "Validation must finish successfully before editing.")
        data = await _payload(request)
        if require_revision and "revision" not in data:
            raise HTTPException(409, "Refresh the review before editing.")
        if request.scope["route"].path in _REVISION_REQUIRED and (
            not isinstance(data.get("revision"), str) or not data["revision"]
        ):
            raise HTTPException(400, "A review revision is required.")
        return data

    body = Depends(command)

    def lookup(key):
        """Resolve a unique active citekey or reject an ambiguous or unknown row."""
        if not isinstance(key, str) or not key:
            raise HTTPException(400, "An entry_key is required.")
        if key in review.duplicates:
            raise HTTPException(409, f"Duplicate citekey: {key}")
        if key not in review.by_key:
            raise HTTPException(404, "Entry not found.")
        return review.by_key[key]

    def check_revision(data):
        """Reject concurrent commands while retrying, including those from old tabs."""
        if review.retrying:
            raise HTTPException(409, "A retry is already running.")
        if data.get("revision", revision) != revision:
            raise HTTPException(409, "The review has changed. Refresh before editing.")

    @contextmanager
    def mutation(data, *, legacy_noop=False):
        """Serialize review edits with reads and revalidation, including revision checks."""
        with review_lock:
            check_revision(data)
            if review.issues:
                raise HTTPException(409, " ".join(review.issues))
            if review.legacy and legacy_noop:
                yield
                return
            with validator._lock:
                review.check_generation(validator)
                yield
                review.db = validator.db

    def local_entry(key):
        """Fetch the latest persisted entry in constant time, even after a restore."""
        index = positions.get(key)
        return validator.db.entries[index] if index is not None else {}

    def saved(key):
        return getattr(validator, "applied", {}).get(key, {})

    def pending(key):
        """Return only fields awaiting a decision in this revision."""
        return {
            f: choices
            for f, choices in review.options[key].items()
            if f not in saved(key) and (key, f) not in rejected
        }

    def automatic(key):
        """Return precisely the pending fills authorized for bulk or batch actions."""
        if review.issues or review.generation is None:
            return {}
        result = review.by_key[key]
        local = local_entry(key)
        return {
            field: choices[0]["source"]
            for field, choices in pending(key).items()
            if len(choices) == 1
            and choices[0]["automatic"]
            and choices[0]["source"]
            and not local.get(field)
            and not result.original_values.get(field)
            and _group(result, field, choices[0]) == "fields_updated"
        }

    def summary(result, *, detail=False, index=None):
        """Emit searchable metadata and counts, expanding diagnostics only on demand."""
        key = result.entry_key
        decision = getattr(result, "decision", None)
        status = getattr(decision, "status", "unverified")
        failed = _failed(result)
        duplicate = key in review.duplicates
        local = local_entry(key)
        if duplicate:
            local = getattr(result, "original_values", {})
            if index is not None and index < len(validator.db.entries):
                candidate = validator.db.entries[index]
                if candidate["ID"] == key:
                    local = candidate
        # Only the local facts change. Identity decisions and provider data still
        # refer to the publication and values the user originally reviewed.
        current = validator.lint_entry(local, positions[key]) if saved(key) else result
        lint = getattr(current, "lint_messages", ())
        errors = sum(item.level == "error" for item in lint) + int(duplicate)
        available = pending(key)
        fills = automatic(key)
        groups: Dict[str, List[str]] = {group: [] for group in _GROUPS}
        groups["fields_identical"] = list(getattr(result, "fields_identical", {}))
        for field, choices in available.items():
            groups[_group(result, field, choices[0])].append(field)
        row = {
            **groups,
            "key": key,
            "line": getattr(result, "line", None),
            "duplicate": duplicate,
            **{name: local.get(name, "") for name in ("title", "author", "year", "doi")},
            "status": status,
            "reason": getattr(decision, "reason", "No verified match decision."),
            "failed": failed,
            "checking": status == "checking",
            "attention": bool(
                errors or failed or available or status not in ("confirmed", "skipped", "checking")
            ),
            "errors": errors,
            "warnings": sum(item.level == "warning" for item in lint),
            "saved_count": len(saved(key)),
            "rejected": [f for f in review.options[key] if (key, f) in rejected],
            "signatures": {
                field: signature
                for field, signature in review.signatures[key].items()
                if field not in saved(key)
            },
            "has_doi": getattr(current, "has_doi", False),
            "invalid_doi": bool(local.get("doi", "").strip())
            and not valid_doi(normalize_doi(local["doi"])),
            "doi_valid": getattr(decision, "doi_valid", False),
            "has_arxiv": getattr(current, "has_arxiv", False),
            "arxiv_valid": getattr(decision, "arxiv_valid", False),
            "automatic": list(fills),
            "automatic_sources": fills,
        }
        if detail:
            row["revision"] = revision
            row["messages"] = _messages(result, lint)
            row["lint_messages"] = [asdict(item) for item in lint]
        return row

    @app.get("/")
    def index():
        """Load the bundled review shell without embedding any bibliography text."""
        return _asset("review.html", "text/html")

    @app.get("/review.js")
    def script():
        """Serve the compiled client from the installed package."""
        return _asset("review.js", "text/javascript")

    @app.get("/review.css")
    def styles():
        """Use the stylesheet paired with this installed client."""
        return _asset("review.css", "text/css")

    def listing():
        """Build a full review snapshot for first load and global operations."""
        total = len(review.results)
        return {
            "entries": [summary(r, index=i) for i, r in enumerate(review.results)],
            "issues": review.issues,
            "retryable": review.retryable and not review.retrying,
            "progress": progress
            if progress is not None
            else {
                "running": False,
                "completed": total,
                "total": total,
            },
            "file": validator.bib_file.name,
            "destination": destination,
            "in_place": in_place,
            "storage_key": storage_key,
            "citations": citations,
            "offline": validator.offline,
            "revision": revision,
        }

    @app.get("/api/entries")
    def entries():
        """Provide one consistent revision without serializing provider payloads."""
        with review_lock:
            return JSONResponse(listing(), headers=_NO_CACHE)

    @app.get("/api/entry/{entry_key:path}")
    def entry(entry_key: str):
        """Keep detail, applied choices and revision consistent across clients."""
        with review_lock:
            return JSONResponse(detail_for(entry_key), headers=_NO_CACHE)

    def detail_for(entry_key: str):
        """Combine immutable evidence with the current bibliography and review choices."""
        result = lookup(entry_key)
        local = local_entry(entry_key)
        evidence = getattr(result, "evidence", {})
        sources = dict(getattr(result, "field_sources", {}))
        originals = dict(getattr(result, "original_values", {}))
        groups: Dict[str, dict] = {group: {} for group in _GROUPS}
        groups["fields_identical"] = dict(getattr(result, "fields_identical", {}))
        for field, choices in review.options[entry_key].items():
            default = choices[0]
            sources[field] = applied_sources.get((entry_key, field), default["source"])
            originals[field] = default["original"]
            if field in saved(entry_key) or (entry_key, field) in rejected:
                continue
            group = _group(result, field, default)
            old, new = default["original"], default["value"]
            groups[group][field] = (
                {"old": old, "new": new}
                if group == "fields_updated"
                else {"bibtex": old, "api": new}
            )
        return {
            **summary(result, detail=True),
            **groups,
            "entry_key": entry_key,
            "original_values": originals,
            "field_sources": sources,
            "field_source_options": {
                f: [o["source"] for o in choices if o["selectable"]]
                for f, choices in review.options[entry_key].items()
            },
            "all_sources_data": {k: e.data for k, e in evidence.items()}
            or getattr(result, "all_sources_data", {}),
            "evidence": {k: {"status": e.status, "reason": e.reason} for k, e in evidence.items()},
            "proposals": review.options[entry_key],
            "applied": saved(entry_key),
            "fields_not_in_api": {
                f: value
                for f, value in local.items()
                if f not in ("ID", "ENTRYTYPE")
                and f not in review.options[entry_key]
                and f not in groups["fields_identical"]
            },
        }

    def write(changes):
        """Publish reviewed sources only after the single atomic write succeeds."""
        _apply(validator.apply_changes, changes)
        for key, fields in changes.items():
            applied_sources.update({(key, f): source for f, source in fields.items()})
            staged.pop(key, None)

    def updated(keys=None):
        """Advance the revision and report affected rows or the full list for bulk actions."""
        nonlocal revision, storage_key
        revision = uuid4().hex
        storage_key = validator.review_key()
        if keys is None:
            return listing()
        return {
            "success": True,
            "revision": revision,
            "storage_key": storage_key,
            "changed": [summary(review.by_key[key]) for key in keys],
        }

    def queued(data):
        """Authorize only pending automatic fills for both batch preview and save."""
        changes = _targets(data.get("changes"), "source")
        for key, fields in changes.items():
            allowed = automatic(key) if key in review.by_key else {}
            if any(allowed.get(field) != source for field, source in fields.items()):
                raise HTTPException(409, "Select only pending automatic fills and their sources.")
        return changes

    @app.post("/api/batch")
    def batch(data: dict = body):
        """Save a nonempty selection of currently advertised automatic fills together."""
        with mutation(data):
            changes = queued(data)
            write(changes)
            return updated(changes)

    @app.post("/api/accept_all_global")
    @app.post("/api/accept_all")
    def bulk(request: Request, data: dict = body):
        """Accept current automatic fills, keeping the original full-list response."""
        single = request.url.path.endswith("/accept_all")
        with mutation(data, legacy_noop=True):
            key = lookup(data.get("entry_key")).entry_key if single else None
            changes = {k: automatic(k) for k in ([key] if single else review.by_key)}
            changes = {k: fields for k, fields in changes.items() if fields}
            if changes:
                write(changes)
            return {
                "success": True,
                "modified_count": len(changes),
                **(updated() if changes else listing()),
            }

    @app.post("/api/reject_all_global")
    def reject_all(data: dict = body):
        """Dismiss pending proposals in this session only, preserving saved choices."""
        with mutation(data):
            rejected.update((key, f) for key in review.by_key for f in pending(key))
            staged.clear()
            return {"success": True, "count": len(review.results), **updated()}

    def restorations(data):
        """Authorize an entire group and separate disk edits from session-only rejections."""
        if "restores" in data:
            targets = _targets(data["restores"])
        else:
            targets = _targets([{"entry_key": data.get("entry_key"), "field": data.get("field")}])
        restored: Dict[str, List[str]] = {}
        for key, fields in targets.items():
            lookup(key)
            for field in fields:
                if field not in review.options[key]:
                    raise HTTPException(400, "Unknown field.")
                if field in saved(key):
                    restored.setdefault(key, []).append(field)
                elif (key, field) not in rejected:
                    raise HTTPException(409, "No change to undo.")
        return targets, restored

    @app.post("/api/restore")
    @app.post("/api/undo")
    def restore(data: dict = body):
        """Undo saved or rejected fields, publishing no state until the writer succeeds."""
        with mutation(data):
            targets, restored = restorations(data)
            if restored:
                _apply(validator.apply_changes, {}, restored)
            else:
                _apply(validator.check_current)
            for key, fields in targets.items():
                for field in fields:
                    applied_sources.pop((key, field), None)
                    rejected.discard((key, field))
            return updated(targets)

    def selection(data):
        """Resolve explicit fields and provider choices under the current review lock."""
        key = lookup(data.get("entry_key")).entry_key
        accepted = _fields(data, "accepted_fields")
        declined = _fields(data, "rejected_fields")
        sources = data.get("selected_sources", {})
        if not isinstance(sources, dict) or sources.keys() - set(accepted):
            raise HTTPException(400, "Choose a source only for an accepted field.")
        if (not accepted and not declined) or set(accepted).intersection(declined):
            raise HTTPException(400, "Choose each field once.")
        available = pending(key)
        if (set(accepted) | set(declined)) - available.keys():
            raise HTTPException(409, "Unknown or already reviewed field.")
        chosen = {}
        for field in accepted:
            choices = available[field]
            source = sources.get(field, "")
            if not isinstance(source, str):
                raise HTTPException(400, "Source must be a name.")
            choice = (
                choices[0]
                if source == ""
                else next((o for o in choices if o["source"] == source), None)
            )
            if not choice or not choice["selectable"]:
                raise HTTPException(409, "No verified proposal from that source.")
            if (len(accepted) + len(declined) > 1 or not source) and not choice["automatic"]:
                raise HTTPException(400, "Accept this field individually with its source.")
            chosen[field] = choice
        changes = {key: {f: o["source"] for f, o in chosen.items()}} if chosen else {}
        return key, chosen, declined, changes

    @app.post("/api/preview")
    def preview(data: dict = body):
        """Show the same checked destination change as a save or undo, without staging."""
        with mutation(data):
            changes, restored = {}, {}
            if "changes" in data:
                changes = queued(data)
            elif "restores" in data:
                _, restored = restorations(data)
            else:
                _, _, _, changes = selection(data)
            if changes or restored:
                diff = _apply(validator.preview_changes, changes, restored)
            else:
                # A rejection does not replace even an existing separate destination.
                _apply(validator.check_current)
                diff = ""
            return {"diff": diff, "revision": revision}

    @app.post("/api/accept")
    @app.post("/api/save")
    def save(request: Request, data: dict = body):
        """Save explicit field choices, or stage a legacy preview without writing."""
        with mutation(data):
            key, chosen, declined, changes = selection(data)
            if request.url.path.endswith("/accept"):
                if declined:
                    raise HTTPException(400, "Use /api/save to reject fields.")
                staged.setdefault(key, {}).update({f: o["value"] for f, o in chosen.items()})
            else:
                if changes:
                    write(changes)
                else:
                    _apply(validator.check_current)
                rejected.update((key, f) for f in declined)
                staged.pop(key, None)
            return {
                **updated([key]),
                "accepted_count": len(chosen),
                "file": str(getattr(validator, "output_file", "")),
            }

    @app.post("/api/resume")
    def resume(data: dict = body):
        """Reinstate only still-pending rejections with exactly matching proposals."""
        with mutation(data):
            targets = _targets(data.get("rejected"), "signature")
            for key, fields in targets.items():
                lookup(key)
                available = pending(key)
                for field, signature in fields.items():
                    if field not in available or signature != review.signatures[key].get(field):
                        raise HTTPException(409, "A draft choice is no longer available.")
            _apply(validator.check_current)
            for key, fields in targets.items():
                rejected.update((key, field) for field in fields)
                staged.pop(key, None)
            return updated(targets)

    @app.post("/api/retry")
    def retry(data: dict = body):
        """Retry failed records on a worker thread and publish one new review revision."""
        nonlocal review
        with review_lock:
            check_revision(data)
            if not review.retryable:
                raise HTTPException(409, "This review has no retryable lookups.")
            previous = review
            previous.retrying = True
        try:
            # Commands check retrying before taking the validator lock. Reads can
            # keep serving the previous locked report throughout provider I/O.
            with validator._lock:
                previous.check_generation(validator)
                fresh = _Review(validator, _apply(validator.retry_failed), None, citations)
                with review_lock:
                    review = fresh
                    app.state.results = review.results
                    return updated()
        finally:
            with review_lock:
                previous.retrying = False

    return app


def run_gui(validator, port: int) -> int:
    """Keep the in-memory review on loopback for the lifetime of the process."""
    return serve_gui(create_gui_app(validator, validator.results), port)


def serve_gui(app: FastAPI, port: int) -> int:
    """Host either a fixed or live review on loopback and return the process status."""
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    url = f"http://127.0.0.1:{port}/"
    print(f"Review the bibliography at {url}", file=sys.stderr)
    browser = threading.Timer(1, webbrowser.open, args=(url,))
    browser.daemon = True
    browser.start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=port)
    except KeyboardInterrupt:
        return 0
    except (OSError, SystemExit) as error:
        print(f"Could not start the review server. {error}", file=sys.stderr)
        return 1
    finally:
        browser.cancel()
    return 0
