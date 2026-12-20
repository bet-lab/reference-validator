"""Show local bibliography diagnostics while the CLI checks publication metadata."""

import sys
from contextlib import asynccontextmanager
from dataclasses import replace
from threading import Event, Lock, Thread
from typing import Optional

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from .gui import create_gui_app, serve_gui
from .matching import Decision
from .validator import BibTeXValidator, ValidationResult

__all__ = ["create_live_app", "run_live_gui"]


def create_live_app(
    validator: BibTeXValidator,
    *,
    max_workers: int = 30,
    show_progress: bool = False,
    citations: Optional[dict] = None,
) -> FastAPI:
    """Own a single validation run and switch atomically to its editable review.

    Progress and preview reads never acquire the validator's write lock. Every
    interim app stays read-only, including requests still in flight at turnover.
    """
    rows = [] if validator.offline else validator.preview_results()
    total = len(validator.db.entries)
    completed = 0
    stop = Event()
    lock = Lock()
    building = Lock()
    preview: Optional[FastAPI] = None
    final: Optional[FastAPI] = None

    def publish(index: int, result: ValidationResult) -> None:
        """Replace just one row and invalidate the cached read-only snapshot."""
        nonlocal completed, preview
        with lock:
            # The last completion and editing permissions become visible together.
            if completed + 1 == total:
                return
            rows[index] = result
            completed += 1
            preview = None

    def validate() -> None:
        """Publish a final review only after the validator has secured its results."""
        nonlocal final, completed, preview
        try:
            results = validator.validate_all(
                show_progress=show_progress,
                max_workers=max_workers,
                on_result=None if validator.offline else publish,
                cancel=stop,
            )
            if stop.is_set():
                return
            review = create_gui_app(validator, results, require_revision=True, citations=citations)
            count = total
        except Exception as error:
            if stop.is_set():
                return
            print(f"Validation stopped: {error}", file=sys.stderr)
            count = completed
            stopped = [
                replace(row, decision=Decision("unverified", "Validation stopped."))
                if row.decision.status == "checking"
                else row
                for row in (rows or validator.preview_results())
            ]
            progress = {
                "running": False,
                "completed": count,
                "total": total,
                "error": "Validation stopped unexpectedly. Check the terminal and restart review.",
            }
            review = create_gui_app(validator, stopped, progress=progress, citations=citations)
        with lock:
            final = review
            preview = None
            completed = count
            rows.clear()

    def snapshot() -> FastAPI:
        """Build at most one read-only view per observed update, away from the event loop."""
        nonlocal preview
        with building:
            with lock:
                if final is not None:
                    return final
                if preview is not None:
                    return preview
                records = tuple(rows)
                progress = {"running": True, "completed": completed, "total": total}
            view = create_gui_app(validator, records, progress=progress, citations=citations)
            with lock:
                if final is not None:
                    return final
                if completed == progress["completed"]:
                    preview = view
                return view

    @asynccontextmanager
    async def lifespan(app):
        """Stop queued jobs and provider cooldowns when the loopback server exits."""
        worker = Thread(target=validate, name="bibliography-validation", daemon=True)
        if not validator.offline:
            worker.start()
        try:
            yield
        finally:
            stop.set()
            if worker.is_alive():
                await run_in_threadpool(worker.join, 0.25)

    if validator.offline:
        validate()
    app = FastAPI(openapi_url=None, lifespan=lifespan)

    @app.get("/api/progress")
    async def progress():
        """Report completion without copying or serializing any bibliography rows."""
        with lock:
            data = {"running": final is None, "completed": completed, "total": total}
        return JSONResponse(data, headers={"Cache-Control": "no-store"})

    async def dispatch(scope, receive, send):
        """Route each request through a single snapshot's ordinary review handlers."""
        with lock:
            review = final or preview
        if review is None:
            if scope.get("method") == "POST":
                # Reject at arrival, without waiting for a snapshot or risking
                # dispatch to a different review after the final lookup.
                response = JSONResponse({"detail": "Validation is in progress."}, status_code=409)
                await response(scope, receive, send)
                return
            review = await run_in_threadpool(snapshot)
        await review(scope, receive, send)

    app.mount("/", dispatch)
    return app


def run_live_gui(
    validator: BibTeXValidator,
    port: int,
    *,
    max_workers: int,
    show_progress: bool,
    citations: Optional[dict] = None,
) -> int:
    """Launch a loopback review with one citation check shared by all snapshots."""
    app = create_live_app(
        validator, max_workers=max_workers, show_progress=show_progress, citations=citations
    )
    return serve_gui(app, port)
