"""Local, offline-capable review of a single validation run."""

import json
import sys
import threading
import webbrowser
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from typing import Dict, List, Optional
from uuid import uuid4

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .matching import Decision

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
}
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


def _choices(result):
    """Only proposals authorize edits. Old reports can still be inspected."""
    decision: Optional[Decision] = getattr(result, "decision", None)
    fields = {}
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
    allowed = _POST_FIELDS.get(request.scope["route"].path)
    if allowed is None or not isinstance(data, dict) or data.keys() - allowed - {"revision"}:
        raise HTTPException(400, "Unexpected request data.")
    return data


def _batch(data: dict) -> Dict[str, Dict[str, str]]:
    """Group explicit source selections, refusing ambiguous or repeated field targets."""
    items = data.get("changes")
    if not isinstance(data.get("revision"), str) or not data["revision"]:
        raise HTTPException(400, "A review revision is required.")
    if not isinstance(items, list) or not items:
        raise HTTPException(400, "Choose at least one field.")
    changes: Dict[str, Dict[str, str]] = {}
    for item in items:
        if (
            not isinstance(item, dict)
            or item.keys() != {"entry_key", "field", "source"}
            or not all(isinstance(value, str) and value for value in item.values())
        ):
            raise HTTPException(400, "Choose an entry, field and source for every change.")
        selected = changes.setdefault(item["entry_key"], {})
        if item["field"] in selected:
            raise HTTPException(400, "Choose each field once.")
        selected[item["field"]] = item["source"]
    return changes


def _fields(data, name):
    fields = data.get(name, [])
    if not isinstance(fields, list) or not all(isinstance(f, str) and f for f in fields):
        raise HTTPException(400, f"{name} must be a list of field names.")
    if len(set(fields)) != len(fields):
        raise HTTPException(400, f"Duplicate field in {name}.")
    return fields


def _apply(operation, *args):
    try:
        operation(*args)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    except OSError as error:
        raise HTTPException(500, f"Cannot save the bibliography. {error}") from error


def create_gui_app(
    validator, results, *, progress: Optional[dict] = None, require_revision: bool = False
) -> FastAPI:
    """Review a fixed run. Progress snapshots are read-only and never wait for validation.

    Live clients must send the revision of the review they saw. Static callers can
    opt into that check or omit the revision on pre-existing single-review routes.
    """
    app = FastAPI(title="BibTeX Validator", openapi_url=None)
    app.state.validator = validator
    revision = uuid4().hex
    review_lock = threading.RLock()
    reviewed_db = validator.db
    reviewed = tuple(results)
    legacy = all(getattr(r, "decision", None) is None for r in reviewed)
    generation = None
    if progress is None and not legacy:
        with validator._lock:
            generation = validator._review_generation(reviewed)
    # Keep the displayed report stable even if a caller edits public results.
    results = deepcopy(generation if generation is not None else list(reviewed))
    app.state.results = results
    # /accept stages a preview only. /save always requires an explicit field list.
    staged = app.state.accepted_changes = {}
    rejected = set()
    applied_sources = {}
    by_key = {r.entry_key: r for r in results}
    options = {key: _choices(r) for key, r in by_key.items()}
    issues: List[str] = list(getattr(validator, "issues", ()))
    # The writer reparses in source order and replaces the DB on each successful
    # commit. Keep positions, not references to the original entry dictionaries.
    positions = {entry["ID"]: i for i, entry in enumerate(validator.db.entries)}
    counts = Counter(entry["ID"] for entry in validator.db.entries)
    duplicates = {key for key, count in counts.items() if count > 1}
    duplicates.update(k for k, n in Counter(r.entry_key for r in results).items() if n > 1)
    if duplicates:
        issues.append("Duplicate citekeys: " + ", ".join(sorted(duplicates)))
    if progress is not None and progress.get("error"):
        issues.append(progress["error"])
    elif (progress is None and counts.keys() != by_key.keys()) or any(map(_failed, results)):
        issues.append("Validation is incomplete. Check the report before editing.")
    elif progress is None and not legacy and generation is None:
        issues.append("This review does not match the validated bibliography.")

    async def command(request: Request):
        """Refuse edits to snapshots before inspecting any request payload."""
        if progress is not None:
            raise HTTPException(409, "Validation must finish successfully before editing.")
        data = await _payload(request)
        if require_revision and "revision" not in data:
            raise HTTPException(409, "Refresh the review before editing.")
        return data

    body = Depends(command)

    def lookup(key):
        if not isinstance(key, str) or not key:
            raise HTTPException(400, "An entry_key is required.")
        if key in duplicates:
            raise HTTPException(409, f"Duplicate citekey: {key}")
        if key not in by_key:
            raise HTTPException(404, "Entry not found.")
        return by_key[key]

    @contextmanager
    def mutation(data, *, legacy_noop=False):
        """Serialize review edits with reads and revalidation, including revision checks."""
        nonlocal reviewed_db
        if issues:
            raise HTTPException(409, " ".join(issues))
        with review_lock:
            if data.get("revision", revision) != revision:
                raise HTTPException(409, "The review has changed. Refresh before editing.")
            if legacy and legacy_noop:
                yield
                return
            if generation is None:
                raise HTTPException(409, "This review does not match the validated bibliography.")
            with validator._lock:
                if (
                    validator.db is not reviewed_db
                    or generation is not validator._review_generation(reviewed)
                    or results != generation
                ):
                    raise HTTPException(409, "Validation changed. Open a new review.")
                yield
                reviewed_db = validator.db

    def local_entry(key):
        """Fetch the latest persisted entry in constant time, even after a restore."""
        index = positions.get(key)
        return validator.db.entries[index] if index is not None else {}

    def saved(key):
        return getattr(validator, "applied", {}).get(key, {})

    def pending(key):
        return {
            f: choices
            for f, choices in options[key].items()
            if f not in saved(key) and (key, f) not in rejected
        }

    def automatic(key):
        """Return precisely the pending fills authorized for bulk or batch actions."""
        if issues or generation is None:
            return {}
        result = by_key[key]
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

    def summary(result, *, detail=False):
        """Emit searchable metadata and counts, expanding diagnostics only on demand."""
        key = result.entry_key
        decision = getattr(result, "decision", None)
        status = getattr(decision, "status", "unverified")
        failed = _failed(result)
        local = (
            result.original_values
            if key in duplicates and hasattr(result, "original_values")
            else local_entry(key)
        )
        # Only the local facts change. Identity decisions and provider data still
        # refer to the publication and values the user originally reviewed.
        current = validator.lint_entry(local, positions[key]) if saved(key) else result
        lint = getattr(current, "lint_messages", ())
        errors = sum(item.level == "error" for item in lint)
        available = pending(key)
        fills = automatic(key)
        groups = {group: [] for group in _GROUPS}
        groups["fields_identical"] = list(getattr(result, "fields_identical", {}))
        for field, choices in available.items():
            groups[_group(result, field, choices[0])].append(field)
        row = {
            **groups,
            "key": key,
            "line": getattr(result, "line", None),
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
            "has_doi": getattr(current, "has_doi", False),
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
        total = len(results)
        return {
            "entries": [summary(r) for r in results],
            "issues": issues,
            "progress": progress
            if progress is not None
            else {
                "running": False,
                "completed": total,
                "total": total,
            },
            "file": validator.bib_file.name,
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
        groups = {group: {} for group in _GROUPS}
        groups["fields_identical"] = dict(getattr(result, "fields_identical", {}))
        for field, choices in options[entry_key].items():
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
                for f, choices in options[entry_key].items()
            },
            "all_sources_data": {k: e.data for k, e in evidence.items()}
            or getattr(result, "all_sources_data", {}),
            "evidence": {k: {"status": e.status, "reason": e.reason} for k, e in evidence.items()},
            "proposals": options[entry_key],
            "applied": saved(entry_key),
            "rejected": [f for f in options[entry_key] if (entry_key, f) in rejected],
            "fields_not_in_api": {
                f: value
                for f, value in local.items()
                if f not in ("ID", "ENTRYTYPE")
                and f not in options[entry_key]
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
        nonlocal revision
        revision = uuid4().hex
        if keys is None:
            return listing()
        return {
            "success": True,
            "revision": revision,
            "changed": [summary(by_key[key]) for key in keys],
        }

    @app.post("/api/batch")
    def batch(data: dict = body):
        """Save a nonempty selection of currently advertised automatic fills together."""
        changes = _batch(data)
        with mutation(data):
            for key, fields in changes.items():
                allowed = automatic(key) if key in by_key else {}
                if any(allowed.get(field) != source for field, source in fields.items()):
                    raise HTTPException(
                        409, "Select only pending automatic fills and their sources."
                    )
            write(changes)
            return updated(changes)

    @app.post("/api/accept_all_global")
    @app.post("/api/accept_all")
    def bulk(request: Request, data: dict = body):
        """Accept current automatic fills, keeping the original full-list response."""
        single = request.url.path.endswith("/accept_all")
        key = lookup(data.get("entry_key")).entry_key if single else None
        with mutation(data, legacy_noop=True):
            changes = {k: automatic(k) for k in ([key] if single else by_key)}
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
            rejected.update((key, f) for key in by_key for f in pending(key))
            staged.clear()
            return {"success": True, "count": len(results), **updated()}

    @app.post("/api/restore")
    def restore(data: dict = body):
        """Undo a saved field or session rejection and report the result to the caller."""
        key = lookup(data.get("entry_key")).entry_key
        field = data.get("field")
        if not isinstance(field, str) or field not in options[key]:
            raise HTTPException(400, "Unknown field.")
        with mutation(data):
            if field in saved(key):
                _apply(validator.apply_changes, {}, {key: [field]})
                applied_sources.pop((key, field), None)
            elif (key, field) in rejected:
                rejected.remove((key, field))
            else:
                raise HTTPException(409, "No change to undo.")
            return updated([key])

    @app.post("/api/accept")
    @app.post("/api/save")
    def save(request: Request, data: dict = body):
        """Save explicit field choices, or stage a legacy preview without writing."""
        key = lookup(data.get("entry_key")).entry_key
        accepted = _fields(data, "accepted_fields")
        declined = _fields(data, "rejected_fields")
        sources = data.get("selected_sources", {})
        if not isinstance(sources, dict) or sources.keys() - set(accepted):
            raise HTTPException(400, "Choose a source only for an accepted field.")
        if (not accepted and not declined) or set(accepted).intersection(declined):
            raise HTTPException(400, "Choose each field once.")
        with mutation(data):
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
            if request.url.path.endswith("/accept"):
                if declined:
                    raise HTTPException(400, "Use /api/save to reject fields.")
                staged.setdefault(key, {}).update({f: o["value"] for f, o in chosen.items()})
            else:
                if chosen:
                    write({key: {f: o["source"] for f, o in chosen.items()}})
                rejected.update((key, f) for f in declined)
                staged.pop(key, None)
            return {
                **updated([key]),
                "accepted_count": len(chosen),
                "file": str(getattr(validator, "output_file", "")),
            }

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
