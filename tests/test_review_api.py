"""Exercise the manuscript review API with real files and offline provider fixtures."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from fastapi.testclient import TestClient

from reference_validator.gui import create_gui_app
from reference_validator.matching import Evidence
from reference_validator.validator import BibTeXValidator

SOURCE = """@article{first,
  title = {First},
  author = {Lee, Jane},
  year = {2025},
  doi = {10.1234/first},
  journal = {Local}
}
@article{second,
  title = {Second},
  author = {Kim, Jo},
  year = {2024},
  doi = {10.1234/second},
  journal = {Local}
}
"""
FILL = {"entry_key": "first", "field": "volume", "source": "crossref"}
CHOICE = {
    "entry_key": "first",
    "accepted_fields": ["journal"],
    "selected_sources": {"journal": "crossref"},
}


def confirmed(entry, offline):
    """Return corroborated evidence with one fill and one explicit conflict."""
    data = {key: entry[key] for key in ("title", "author", "year", "doi")}
    data.update(volume="7", journal="Remote")
    return {"crossref": Evidence("found", data, method="doi", identifier=entry["doi"])}


def interrupted(entry, offline):
    """Fail only the second lookup so the entire run remains locked."""
    if entry["ID"] == "second":
        return {"crossref": Evidence("failed", reason="Unavailable")}
    return confirmed(entry, offline)


class ManuscriptReviewTests(unittest.TestCase):
    """Check the state the browser can observe before and after each command."""

    def setUp(self):
        """Give each review a fresh two-entry bibliography."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "refs.bib"
        self.output = self.source.with_name("out.bib")
        self.source.write_text(SOURCE, encoding="utf-8")

    def open_review(self, *, lookup=confirmed, output=None, offline=False, **options):
        """Start a review with deterministic provider responses and real file snapshots."""
        self.validator = BibTeXValidator(str(self.source), output_file=output, offline=offline)
        with patch.object(self.validator, "lookup", side_effect=lookup):
            results = self.validator.validate_all(show_progress=False)
        app = create_gui_app(self.validator, results, **options)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        return self.listing()

    def listing(self):
        """Read one full review snapshot without fetching provider details."""
        response = self.client.get("/api/entries")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def post(self, path, state, status=200, **payload):
        """Submit the revision the caller saw, including for stale-tab checks."""
        response = self.client.post("/api/" + path, json={"revision": state["revision"], **payload})
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def test_preview_shows_actual_destination_without_changing_review(self):
        """A separate output is replaced, so its old contents must be in the diff."""
        self.output.write_text("previous output\n", encoding="utf-8")
        before = self.open_review(output=str(self.output))
        self.assertEqual(before["destination"], str(self.output))
        self.assertFalse(before["in_place"])
        plan = self.post("preview", before, changes=[FILL])
        self.assertEqual(plan["revision"], before["revision"])
        self.assertIn("-previous output", plan["diff"])
        self.assertIn("+  volume = {7}", plan["diff"])
        self.assertEqual(self.listing(), before)
        self.assertEqual(self.output.read_bytes(), b"previous output\n")
        result = self.post("batch", before, changes=[FILL])
        self.assertEqual(result["storage_key"], self.listing()["storage_key"])
        self.assertNotEqual(result["storage_key"], before["storage_key"])
        self.assertIn(b"volume = {7}", self.output.read_bytes())
        self.assertEqual(self.source.read_text(encoding="utf-8"), SOURCE)
        self.post("preview", before, 409, **CHOICE)
        self.post("preview", result, 409, changes=[FILL])

    def test_preview_enforces_save_and_batch_authorization(self):
        """Only individually approved conflicts can be previewed as replacements."""
        state = self.open_review()
        self.assertTrue(state["in_place"])
        self.assertIsNone(state["citations"])
        self.post("preview", state, 409, changes=[dict(FILL, field="journal")])
        self.post("preview", state, 409, **dict(CHOICE, selected_sources={"journal": "x"}))
        self.post("preview", state, 400, **dict(CHOICE, selected_sources={}))
        self.post("preview", state, 400, changes=[FILL], **CHOICE)
        plan = self.post("preview", state, **CHOICE)
        self.assertIn("-  journal = {Local}", plan["diff"])
        self.assertIn("+  journal = {Remote}", plan["diff"])
        self.assertEqual(self.listing(), state)
        self.assertEqual(self.source.read_text(encoding="utf-8"), SOURCE)
        self.source.write_bytes(b"external edit")
        self.post("preview", state, 409, **CHOICE)
        self.post("save", state, 409, **CHOICE)
        self.assertEqual(self.source.read_bytes(), b"external edit")

    def test_non_utf8_destination_reports_which_file_prevents_preview(self):
        """A replacement diff cannot safely display a non-UTF-8 file as BibTeX."""
        self.output.write_bytes(b"\xff")
        state = self.open_review(output=str(self.output))
        detail = self.post("preview", state, 409, changes=[FILL])["detail"]
        self.assertIn("UTF-8", detail)
        self.assertIn(self.output.name, detail)
        self.assertEqual(self.output.read_bytes(), b"\xff")

    def test_duplicates_retain_each_record_but_no_ambiguous_edits(self):
        """Both conflicting entries can be compared from the list in source order."""
        self.source.write_text(SOURCE.replace("{second,", "{first,"), encoding="utf-8")
        state = self.open_review()
        self.assertTrue(state["issues"])
        a, b = state["entries"]
        self.assertEqual((a["line"], a["title"], a["author"]), (1, "First", "Lee, Jane"))
        self.assertEqual((b["line"], b["title"], b["author"]), (8, "Second", "Kim, Jo"))
        for row in (a, b):
            self.assertTrue(row["duplicate"] and row["attention"] and row["errors"])
            self.assertEqual(row["signatures"], {})
            for name in ("fields_updated", "fields_conflict", "automatic", "rejected"):
                self.assertEqual(row[name], [])
        self.assertEqual(self.client.get("/api/entry/first").status_code, 409)
        self.post("preview", state, 409, changes=[FILL])
        self.post("batch", state, 409, changes=[FILL])

    def test_preflight_uses_local_doi_syntax_and_keeps_citation_diagnostics(self):
        """Offline review separates missing, malformed and syntactically valid DOI values."""
        self.source.write_text(
            "@misc{bad,year={2025},doi={broken}}\n"
            "@misc{ok,year={2025},doi={https://doi.org/10.1234/OK}}\n"
            "@misc{none,year={2025}}\n",
            encoding="utf-8",
        )
        citations = {
            "file": "paper.aux",
            "keys": ["ok", "missing"],
            "undefined": ["missing"],
            "unused": ["bad", "none"],
            "wildcard": False,
            "error": "",
        }
        state = self.open_review(
            offline=True, lookup=lambda *args, **kwargs: {}, citations=citations
        )
        self.assertEqual(state["citations"], citations)
        self.assertEqual([r["invalid_doi"] for r in state["entries"]], [True, False, False])
        self.post("retry", state, 409)
        self.source.write_text(SOURCE, encoding="utf-8")
        state = self.open_review(citations=dict(citations, error="Malformed artifact"))
        self.assertIn("Malformed artifact", " ".join(state["issues"]))
        self.post("batch", state, 409, changes=[FILL])
        self.assertEqual(self.source.read_text(encoding="utf-8"), SOURCE)

    def test_group_undo_is_atomic_across_saved_and_rejected_fields(self):
        """Undo reopens every selection only after all restorations succeed."""
        initial = self.open_review()
        saved = self.post("batch", initial, changes=[FILL, dict(FILL, entry_key="second")])
        current = self.post("save", saved, entry_key="first", rejected_fields=["journal"])
        restores = [
            {"entry_key": "first", "field": "volume"},
            {"entry_key": "second", "field": "volume"},
            {"entry_key": "first", "field": "journal"},
        ]
        self.assertEqual(current["changed"][0]["rejected"], ["journal"])
        before = self.listing()
        self.post("undo", saved, 409, restores=restores)
        self.post("undo", current, 400, restores=restores * 2)
        self.post("undo", current, 409, restores=restores + [dict(restores[2], entry_key="second")])
        self.assertEqual(self.post("preview", current, restores=restores[2:])["diff"], "")
        plan = self.post("preview", current, restores=restores)
        self.assertEqual(plan["diff"].count("-  volume = {7}"), 2)
        self.assertEqual(self.listing(), before)
        self.assertEqual(self.source.read_bytes().count(b"volume = {7}"), 2)
        result = self.post("undo", current, restores=restores)
        self.assertEqual(result["changed"], initial["entries"])
        self.assertEqual(self.source.read_text(encoding="utf-8"), SOURCE)
        self.post("undo", result, 409, restores=restores)

    def test_failed_group_undo_keeps_rejection_and_applied_rows(self):
        """A stale destination cannot cause a partial rollback in memory."""
        state = self.open_review()
        saved = self.post("batch", state, changes=[FILL])
        self.post("save", saved, entry_key="first", rejected_fields=["journal"])
        before = self.listing()
        self.source.write_bytes(b"changed elsewhere")
        for route in ("preview", "undo"):
            self.post(
                route,
                before,
                409,
                restores=[{"entry_key": "first", "field": f} for f in ("journal", "volume")],
            )
        self.assertEqual(self.listing(), before)
        self.assertEqual(self.source.read_bytes(), b"changed elsewhere")

    def test_resumable_rejections_bind_to_current_choices_and_never_write(self):
        """Reject the entire draft if any signature changed across review restarts."""
        state = self.open_review()
        row = state["entries"][0]
        rejected = [
            {"entry_key": "first", "field": field, "signature": row["signatures"][field]}
            for field in ("journal", "volume")
        ]
        self.post("resume", state, 400, rejected=rejected * 2)
        receipt = self.post("resume", state, rejected=rejected)
        changed = receipt["changed"][0]
        self.assertCountEqual(changed["rejected"], ["journal", "volume"])
        self.assertEqual(changed["signatures"], row["signatures"])
        self.assertEqual(changed["automatic"], [])
        self.assertEqual(receipt["storage_key"], state["storage_key"])
        self.post("resume", receipt, 409, rejected=rejected)

        def changed_volume(entry, offline):
            """A later lookup keeps one proposal unchanged and corrects another."""
            data = confirmed(entry, offline)
            data["crossref"].data["volume"] = "9"
            return data

        later = self.open_review(lookup=changed_volume)
        self.assertEqual(later["storage_key"], state["storage_key"])
        self.post("resume", later, 409, rejected=rejected)
        self.assertEqual(self.listing(), later)
        self.post("resume", later, rejected=rejected[:1])
        fresh = self.open_review()
        self.source.write_bytes(b"edited outside review")
        self.post("resume", fresh, 409, rejected=rejected)
        self.assertEqual(self.source.read_bytes(), b"edited outside review")

    def test_retry_only_unlocks_after_success_and_invalidates_stale_tabs(self):
        """A second failure leaves the old write lock in place until recovery."""
        state = self.open_review(lookup=interrupted)
        self.assertTrue(state["retryable"])
        self.assertIn("Retry", " ".join(state["issues"]))
        self.post("preview", state, 409, changes=[FILL])
        with patch.object(self.validator, "lookup", side_effect=interrupted):
            failed = self.post("retry", state)
        self.assertTrue(failed["issues"])
        self.assertTrue(failed["retryable"])
        self.assertTrue(failed["entries"][1]["failed"])
        self.post("batch", failed, 409, changes=[FILL])
        with patch.object(self.validator, "lookup", side_effect=confirmed):
            complete = self.post("retry", failed)
        self.assertEqual(complete, self.listing())
        self.assertFalse(complete["issues"])
        self.assertFalse(complete["retryable"])
        self.assertFalse(any(row["failed"] for row in complete["entries"]))
        self.post("retry", complete, 409)
        self.post("batch", state, 409, changes=[FILL])
        self.post("batch", complete, changes=[FILL])
        self.assertEqual(self.source.read_bytes().count(b"volume = {7}"), 1)

    def test_retry_is_not_offered_on_invalid_or_partial_reviews(self):
        """A metadata failure cannot override an independent validation lock."""
        for options in (
            {"offline": True},
            {"citations": {"error": "Unreadable citation file"}},
            {"progress": {"running": True, "completed": 1, "total": 2}},
        ):
            with self.subTest(options=options):
                state = self.open_review(lookup=interrupted, **options)
                self.assertFalse(state["retryable"])
                self.post("retry", state, 409)
        stale = self.open_review(lookup=interrupted)
        self.source.write_bytes(b"changed externally")
        self.post("retry", stale, 409)
        self.assertEqual(self.listing(), stale)

    def test_retry_keeps_reads_live_and_rejects_concurrent_commands(self):
        """A blocked provider must not stall the review or admit concurrent retries."""
        state = self.open_review(lookup=interrupted)
        started, release = Event(), Event()

        def slow(entry, offline):
            """Hold the second lookup until the browser has read the old snapshot."""
            started.set()
            if not release.wait(5):
                raise TimeoutError("Review did not stay responsive")
            return confirmed(entry, offline)

        controlled = patch.object(self.validator, "lookup", side_effect=slow)
        with self.client, controlled, ThreadPoolExecutor(max_workers=1) as worker:
            task = worker.submit(self.post, "retry", state)
            try:
                self.assertTrue(started.wait(2))
                self.assertEqual(self.listing(), dict(state, retryable=False))
                self.post("retry", state, 409)
                self.post("batch", state, 409, changes=[FILL])
            finally:
                release.set()
            self.assertFalse(task.result(timeout=5)["issues"])

    def test_new_routes_require_revision_and_reject_ambiguous_or_cross_site_posts(self):
        """A static client also needs an explicit reviewed revision on each new route."""
        state = self.open_review()
        for route in ("preview", "undo", "retry", "resume"):
            path = "/api/" + route
            with self.subTest(route=route):
                self.assertEqual(self.client.post(path, json={}).status_code, 400)
                self.post(route, state, 400, unexpected=1)
                self.post(route, state, 409, revision="old")
                cross = self.client.post(path, headers={"origin": "https://example.org"})
                self.assertEqual(cross.status_code, 403)
        self.assertEqual(self.listing(), state)
