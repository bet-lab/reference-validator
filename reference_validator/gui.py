"""Local, offline-capable review of a single validation run."""

from __future__ import annotations

import json
import sys
import threading
import webbrowser
from collections import Counter
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .matching import Decision

_GROUPS = ("fields_updated", "fields_conflict", "fields_different", "fields_identical")


def _choices(result):
    """Only proposals authorize edits. Old reports can still be inspected."""
    decision: Decision | None = getattr(result, "decision", None)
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


def _messages(result) -> list[str]:
    messages: list[str] = [
        *getattr(result, "errors", ()),
        *getattr(result, "warnings", ()),
    ]
    for lint in getattr(result, "lint_messages", ()):
        formatted = f"[{lint.code}] {lint.message}"
        if lint.message not in messages and formatted not in messages:
            messages.append(formatted)
    return list(dict.fromkeys(messages))


def _unique_object(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("Duplicate JSON key")
    return data


async def _payload(request, *allowed):
    origin = request.headers.get("origin")
    if (origin and origin != str(request.base_url).rstrip("/")) or (
        request.headers.get("sec-fetch-site") == "cross-site"
    ):
        raise HTTPException(403, "Use the local review page to make changes.")
    try:
        data = json.loads(await request.body() or b"{}", object_pairs_hook=_unique_object)
    except ValueError as error:
        raise HTTPException(400, str(error)) from error
    if not isinstance(data, dict) or data.keys() - set(allowed):
        raise HTTPException(400, "Unexpected request data.")
    return data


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


def create_gui_app(validator, results) -> FastAPI:
    """Serve a fixed set of proposals and reflect only successfully saved values."""
    app = FastAPI(title="BibTeX Validator", openapi_url=None)
    app.state.validator = validator
    reviewed = tuple(results)
    legacy = all(getattr(r, "decision", None) is None for r in reviewed)
    generation = None
    if not legacy:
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
    issues: list[str] = list(getattr(validator, "issues", ()))
    counts = Counter(entry["ID"] for entry in validator.db.entries)
    duplicates = {key for key, count in counts.items() if count > 1}
    duplicates.update(k for k, n in Counter(r.entry_key for r in results).items() if n > 1)
    if duplicates:
        issues.append("Duplicate citekeys: " + ", ".join(sorted(duplicates)))
    if counts.keys() != by_key.keys() or any(
        getattr(r, "failed", False)
        or any(e.status == "failed" for e in getattr(r, "evidence", {}).values())
        for r in results
    ):
        issues.append("Validation is incomplete. Check the report before editing.")

    def lookup(key):
        if not isinstance(key, str) or not key:
            raise HTTPException(400, "An entry_key is required.")
        if key in duplicates:
            raise HTTPException(409, f"Duplicate citekey: {key}")
        if key not in by_key:
            raise HTTPException(404, "Entry not found.")
        return by_key[key]

    @contextmanager
    def mutation():
        if issues:
            raise HTTPException(409, " ".join(issues))
        if generation is None:
            raise HTTPException(409, "This review does not match the validated bibliography.")
        # No awaits in this section. Revalidation and the writer share this RLock.
        with validator._lock:
            if generation is not validator._review_generation(reviewed) or results != generation:
                raise HTTPException(409, "Validation changed. Open a new review.")
            yield

    def saved(key):
        return getattr(validator, "applied", {}).get(key, {})

    def pending(key):
        return {
            f: choices
            for f, choices in options[key].items()
            if f not in saved(key) and (key, f) not in rejected
        }

    def automatic(key):
        return {
            field: choices[0]["source"]
            for field, choices in pending(key).items()
            if choices[0]["automatic"]
            and _group(by_key[key], field, choices[0]) == "fields_updated"
        }

    def summary(result):
        key = result.entry_key
        decision = getattr(result, "decision", None)
        groups = {group: [] for group in _GROUPS}
        groups["fields_identical"] = list(getattr(result, "fields_identical", {}))
        for field, choices in pending(key).items():
            groups[_group(result, field, choices[0])].append(field)
        return {
            **groups,
            "key": key,
            "line": getattr(result, "line", None),
            "status": getattr(decision, "status", "unverified"),
            "reason": getattr(decision, "reason", "No verified match decision."),
            "failed": getattr(result, "failed", False),
            "has_doi": getattr(result, "has_doi", False),
            "doi_valid": getattr(decision, "doi_valid", False),
            "has_arxiv": getattr(result, "has_arxiv", False),
            "arxiv_valid": getattr(decision, "arxiv_valid", False),
            "automatic": [] if issues else list(automatic(key)),
        }

    @app.get("/", response_class=HTMLResponse)
    async def index():
        return HTMLResponse(
            Path(__file__).with_name("review.html").read_text(encoding="utf-8"),
            headers={
                "Content-Security-Policy": "default-src 'none'; script-src 'unsafe-inline'; "
                "style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"
            },
        )

    @app.get("/api/entries")
    async def entries():
        return {"entries": [summary(r) for r in results], "issues": issues}

    @app.get("/api/entry/{entry_key:path}")
    async def entry(entry_key: str):
        result = lookup(entry_key)
        local = next((e for e in validator.db.entries if e["ID"] == entry_key), {})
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
            **summary(result),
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
            "messages": _messages(result),
        }

    @app.post("/api/accept_all_global")
    @app.post("/api/accept_all")
    async def bulk(request: Request):
        single = request.url.path.endswith("/accept_all")
        data = await _payload(request, *(("entry_key",) if single else ()))
        key = lookup(data.get("entry_key")).entry_key if single else None
        if legacy and not issues:
            return {"success": True, "modified_count": 0, **await entries()}
        with mutation():
            changes = {k: automatic(k) for k in ([key] if single else by_key)}
            changes = {k: fields for k, fields in changes.items() if fields}
            if changes:
                # Apply exactly the pending choices shown in this review.
                _apply(validator.apply_changes, changes)
                for k, fields in changes.items():
                    applied_sources.update({(k, f): source for f, source in fields.items()})
                    staged.pop(k, None)
        return {"success": True, "modified_count": len(changes), **await entries()}

    @app.post("/api/reject_all_global")
    async def reject_all(request: Request):
        await _payload(request)
        with mutation():
            rejected.update((key, f) for key in by_key for f in pending(key))
            staged.clear()
        return {"success": True, "count": len(results)}

    @app.post("/api/restore")
    async def restore(request: Request):
        data = await _payload(request, "entry_key", "field")
        key = lookup(data.get("entry_key")).entry_key
        field = data.get("field")
        if not isinstance(field, str) or field not in options[key]:
            raise HTTPException(400, "Unknown field.")
        with mutation():
            if field in saved(key):
                _apply(validator.apply_changes, {}, {key: [field]})
                applied_sources.pop((key, field), None)
            elif (key, field) in rejected:
                rejected.remove((key, field))
            else:
                raise HTTPException(409, "No change to undo.")
        return {"success": True}

    @app.post("/api/accept")
    @app.post("/api/save")
    async def save(request: Request):
        data = await _payload(
            request,
            "entry_key",
            "accepted_fields",
            "rejected_fields",
            "selected_sources",
        )
        key = lookup(data.get("entry_key")).entry_key
        accepted = _fields(data, "accepted_fields")
        declined = _fields(data, "rejected_fields")
        sources = data.get("selected_sources", {})
        if not isinstance(sources, dict) or sources.keys() - set(accepted):
            raise HTTPException(400, "Choose a source only for an accepted field.")
        if (not accepted and not declined) or set(accepted).intersection(declined):
            raise HTTPException(400, "Choose each field once.")
        with mutation():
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
                    _apply(
                        validator.apply_changes,
                        {key: {f: o["source"] for f, o in chosen.items()}},
                    )
                    applied_sources.update({(key, f): o["source"] for f, o in chosen.items()})
                rejected.update((key, f) for f in declined)
                staged.pop(key, None)
        return {
            "success": True,
            "accepted_count": len(chosen),
            "file": str(getattr(validator, "output_file", "")),
        }

    return app


def run_gui(validator, port: int) -> int:
    """Keep the in-memory review on loopback for the lifetime of the process."""
    app = create_gui_app(validator, validator.results)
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
