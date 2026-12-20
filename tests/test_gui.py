"""Exercise browser routes in process, with no server or metadata requests."""

import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from fastapi.routing import APIRoute

from reference_validator.gui import create_gui_app, run_gui
from reference_validator.matching import Evidence
from reference_validator.validator import BibTeXValidator

SOURCE = b"""% Keep the author's text
@article{paper,
  title = {The <script> tag},
  author = {Lee, Jane},
  year = {2025},
  journal = {Local},
  doi = {10.1234/book},
  note = {keep}
}
"""


def evidence(entry, offline):
    data = {k: entry[k] for k in ("title", "author", "year", "doi")}
    data.update(volume="7", journal="New Journal")
    return {
        "crossref": Evidence("found", data, method="doi", identifier=data["doi"]),
        "datacite": Evidence(
            "found",
            dict(data, journal="NEW JOURNAL"),
            method="doi",
            identifier=data["doi"],
        ),
        "dblp": Evidence("skipped", reason="not queried"),
    }


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "review.bib"
        self.source.write_bytes(SOURCE)
        self.validator = BibTeXValidator(str(self.source))
        with patch.object(self.validator, "lookup", side_effect=evidence):
            self.results = self.validator.validate_all(show_progress=False)
        self.app = create_gui_app(self.validator, self.results)
        self.client = self.client_for(self.app)
        self.individual = {
            "entry_key": "paper",
            "accepted_fields": ["journal"],
            "selected_sources": {"journal": "datacite"},
        }

    def client_for(self, app):
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(client.aclose)
        return client

    async def detail(self):
        response = await self.client.get("/api/entry/paper")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def post(self, route, status=200, **payload):
        response = await self.client.post("/api/" + route, json=payload)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    async def listing(self):
        """Return a successful list response without requiring the browser client."""
        response = await self.client.get("/api/entries")
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def test_offline_summary_separates_required_fields_warnings_and_clean_skips(self):
        """Missing required fields merit review even if no provider returned a proposal."""
        self.source.write_bytes(
            SOURCE + b"@misc{missing,title={Paper}}\n@misc{clean,year={2001}}\n"
        )
        validator = BibTeXValidator(str(self.source), offline=True)
        self.client = self.client_for(create_gui_app(validator, validator.validate_all(False)))
        state = await self.listing()
        self.assertEqual(state["file"], "review.bib")
        self.assertTrue(state["offline"])
        self.assertEqual(state["progress"], {"running": False, "completed": 3, "total": 3})
        paper, missing, clean = state["entries"]
        self.assertEqual(
            [paper[k] for k in ("title", "author", "year", "doi")],
            ["The <script> tag", "Lee, Jane", "2025", "10.1234/book"],
        )
        self.assertEqual((paper["errors"], paper["warnings"], paper["attention"]), (0, 2, False))
        self.assertEqual((missing["errors"], missing["attention"]), (1, True))
        self.assertEqual((clean["status"], clean["attention"]), ("skipped", False))
        self.assertFalse(clean["checking"])
        self.assertFalse(clean["failed"])

    async def test_provider_failure_does_not_look_like_a_clean_entry(self):
        """A failed lookup blocks saving even when local metadata has no errors."""
        with patch.object(self.validator, "lookup", return_value={"dblp": Evidence("failed")}):
            results = self.validator.validate_all(False)
        self.client = self.client_for(create_gui_app(self.validator, results))
        state = await self.listing()
        self.assertTrue(state["issues"])
        self.assertTrue(state["entries"][0]["failed"])
        self.assertTrue((await self.detail())["attention"])
        await self.post("reject_all_global", 409)

    async def test_local_lint_tracks_saved_fields_without_changing_the_report(self):
        """A missing required journal is resolved on disk and reported again on undo."""
        source = SOURCE.replace(b"  journal = {Local},\n", b"")
        self.source.write_bytes(source)
        validator = BibTeXValidator(str(self.source))
        with patch.object(validator, "lookup", side_effect=evidence):
            results = validator.validate_all(False)
        original = deepcopy(results)
        self.client = self.client_for(create_gui_app(validator, results))
        before = await self.detail()
        self.assertIn("Missing required field: journal", " ".join(before["messages"]))
        # An empty field with disagreeing providers still requires individual review.
        await self.post(
            "batch",
            409,
            revision=before["revision"],
            changes=[{"entry_key": "paper", "field": "journal", "source": "datacite"}],
        )
        saved = await self.post(
            "save",
            revision=before["revision"],
            entry_key="paper",
            accepted_fields=["journal"],
            selected_sources={"journal": "datacite"},
        )
        self.assertEqual(saved["changed"], (await self.listing())["entries"])
        self.assertEqual(saved["changed"][0]["errors"], 0)
        current = await self.detail()
        self.assertEqual(current["revision"], saved["revision"])
        self.assertNotIn("journal", " ".join(current["messages"]))
        self.assertEqual([lint["field"] for lint in current["lint_messages"]], ["volume", "pages"])
        restored = await self.post(
            "restore", revision=saved["revision"], entry_key="paper", field="journal"
        )
        self.assertEqual(restored["changed"][0]["errors"], 1)
        self.assertEqual((await self.detail())["messages"], before["messages"])
        self.assertEqual(results, original)
        self.assertEqual(self.source.read_bytes(), source)

    async def test_selected_batch_updates_only_listed_entries_and_rejects_replay(self):
        """Two approvals produce one bibliography replacement and two fresh summaries."""
        self.source.write_bytes(
            SOURCE + SOURCE.replace(b"{paper,", b"{other,") + b"@misc{third,year={2001}}\n"
        )
        validator = BibTeXValidator(str(self.source))

        def lookup(entry, offline):
            """Supply the same confirmed metadata for the two article entries only."""
            return {} if entry["ID"] == "third" else evidence(entry, offline)

        with patch.object(validator, "lookup", side_effect=lookup):
            results = validator.validate_all(False)
        self.client = self.client_for(create_gui_app(validator, results))
        state = await self.listing()
        changes = [
            {
                "entry_key": row["key"],
                "field": "volume",
                "source": row["automatic_sources"]["volume"],
            }
            for row in state["entries"][:2]
        ]
        payload = {"revision": state["revision"], "changes": changes}
        with patch.object(validator, "apply_changes", wraps=validator.apply_changes) as writer:
            updated = await self.post("batch", **payload)
            writer.assert_called_once()
        self.assertNotIn("entries", updated)
        self.assertNotEqual(updated["revision"], state["revision"])
        self.assertEqual(updated["changed"], (await self.listing())["entries"][:2])
        for row in updated["changed"]:
            self.assertEqual((row["warnings"], row["saved_count"]), (1, 1))
            self.assertEqual(row["fields_conflict"], ["journal"])
        self.assertEqual(self.source.read_bytes().count(b"volume = {7}"), 2)
        await self.post("batch", 409, **payload)
        await self.post("batch", 409, changes=changes, revision=updated["revision"])
        restored = await self.post(
            "restore", revision=updated["revision"], entry_key="paper", field="volume"
        )
        self.assertEqual(len(restored["changed"]), 1)
        self.assertEqual(restored["changed"][0]["warnings"], 2)
        self.assertEqual(self.source.read_bytes().count(b"volume = {7}"), 1)

    async def test_batch_never_partially_applies_invalid_or_stale_selections(self):
        """Reject malformed targets, invented sources, manual choices and stale disk state."""
        before = await self.detail()
        revision = before["revision"]
        fill = {"entry_key": "paper", "field": "volume", "source": "crossref"}
        await self.post("batch", 400, changes=[fill])
        for changes in (
            [],
            None,
            {},
            [fill, None],
            [fill, fill],
            [dict(fill, source="")],
            [dict(fill, source=4)],
            [dict(fill, source="datacite")],
            [dict(fill, field="journal")],
            [fill, dict(fill, entry_key="other")],
            [fill, dict(fill, field="journal")],
            [fill, dict(fill, field="doi")],
            [fill, dict(fill, value="42")],
        ):
            with self.subTest(changes=changes):
                response = await self.client.post(
                    "/api/batch", json={"revision": revision, "changes": changes}
                )
                self.assertIn(response.status_code, (400, 409))
                self.assertEqual(await self.detail(), before)
                self.assertEqual(self.source.read_bytes(), SOURCE)
        self.source.write_bytes(b"external change")
        await self.post("batch", 409, revision=revision, changes=[fill])
        self.assertEqual(await self.detail(), before)
        self.assertEqual(self.source.read_bytes(), b"external change")

    async def test_ambiguous_oversized_or_cross_site_requests_leave_the_batch_pending(self):
        """One shared request parser must protect the new command as well as old actions."""
        before = await self.detail()
        revision = before["revision"]
        duplicate = (
            f'{{"revision":"{revision}","changes":['
            '{"entry_key":"paper","field":"volume","source":"dblp","source":"crossref"}]}'
        )
        for content, status in (
            (duplicate, 400),
            ("[" * 2000, 400),
            (" " * (8 * 1024**2 + 1), 413),
        ):
            response = await self.client.post("/api/batch", content=content)
            self.assertEqual(response.status_code, status)
        response = await self.client.post(
            "/api/batch",
            headers={"origin": "https://example.org"},
            json={
                "revision": revision,
                "changes": [{"entry_key": "paper", "field": "volume", "source": "crossref"}],
            },
        )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(await self.detail(), before)
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_revision_guards_all_routes_after_session_only_edit_and_restart(self):
        """A stale review cannot override a newer decision, including a rejection."""
        before = await self.listing()
        payloads = {
            "accept": self.individual,
            "save": self.individual,
            "restore": {"entry_key": "paper", "field": "volume"},
            "accept_all": {"entry_key": "paper"},
            "accept_all_global": {},
            "reject_all_global": {},
            "batch": {"changes": [{"entry_key": "paper", "field": "volume", "source": "crossref"}]},
        }
        result = await self.post(
            "save", revision=before["revision"], entry_key="paper", rejected_fields=["volume"]
        )
        self.assertNotEqual(result["revision"], before["revision"])
        for name, payload in payloads.items():
            with self.subTest(route=name):
                await self.post(name, 409, revision=before["revision"], **payload)
        self.assertEqual((await self.detail())["rejected"], ["volume"])
        await self.post("batch", 409, revision=result["revision"], **payloads["batch"])
        self.client = self.client_for(create_gui_app(self.validator, self.results))
        await self.post("batch", 409, revision=before["revision"], **payloads["batch"])
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_two_clients_cannot_both_edit_the_same_revision(self):
        """An unrelated choice in another tab must not silently reuse stale state."""
        review = await self.listing()
        other = self.client_for(self.app)
        responses = await asyncio.gather(
            self.client.post("/api/save", json={**self.individual, "revision": review["revision"]}),
            other.post(
                "/api/save",
                json={
                    "entry_key": "paper",
                    "accepted_fields": ["volume"],
                    "revision": review["revision"],
                },
            ),
        )
        self.assertEqual(sorted(r.status_code for r in responses), [200, 409])
        self.assertEqual((await self.detail())["saved_count"], 1)

    async def test_separate_review_of_the_same_validator_cannot_undo_a_new_save(self):
        """A second app's old revision does not describe a later edit to its validator."""
        other = self.client_for(create_gui_app(self.validator, self.results))
        previous = (await other.get("/api/entries")).json()
        await self.post("save", **self.individual)
        response = await other.post(
            "/api/restore",
            json={"entry_key": "paper", "field": "journal", "revision": previous["revision"]},
        )
        self.assertEqual(response.status_code, 409)
        self.assertIn(b"journal = {NEW JOURNAL}", self.source.read_bytes())

    async def test_running_and_failed_reviews_are_read_only_for_every_route(self):
        """Snapshots need no validator lock and cannot authorize even legacy mutations."""
        unfinished = deepcopy(self.results)
        unfinished[0].decision.status = "checking"
        progress = {"running": True, "completed": 0, "total": 1}
        for phase in (progress, dict(progress, running=False, error="Validation halted")):
            with self.subTest(phase=phase):
                app = create_gui_app(self.validator, unfinished, progress=phase)
                self.client = self.client_for(app)
                listed = await self.listing()
                self.assertEqual(listed["progress"]["running"], phase["running"])
                self.assertTrue((await self.detail())["checking"])
                self.assertFalse(listed["entries"][0]["automatic"])
                if not phase["running"]:
                    self.assertIn("Validation halted", listed["issues"])
                for route in app.routes:
                    if not isinstance(route, APIRoute):
                        self.fail(f"Missing review policy for {route}")
                    if route.methods == {"GET"}:
                        self.assertIn(
                            route.path,
                            {
                                "/",
                                "/review.js",
                                "/review.css",
                                "/api/entries",
                                "/api/entry/{entry_key:path}",
                            },
                        )
                        continue
                    self.assertEqual(route.methods, {"POST"})
                    response = await self.client.post(route.path, json={})
                    self.assertEqual(response.status_code, 409, route.path)
                self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_page_and_reason_are_local_and_author_text_is_data(self):
        """Serve a self-contained client without interpolating bibliography text into code."""
        page = await self.client.get("/")
        self.assertEqual(page.status_code, 200)
        for fragment in ("https://", "http://", "innerHTML", "The <script> tag"):
            self.assertNotIn(fragment, page.text)
        policy = page.headers["content-security-policy"]
        self.assertNotIn("unsafe-inline", policy)
        for directive in ("connect-src", "script-src", "style-src"):
            self.assertIn(f"{directive} 'self'", policy)
        for name, kind in (("review.js", "javascript"), ("review.css", "text/css")):
            self.assertIn(name, page.text)
            response = await self.client.get("/" + name)
            self.assertEqual(response.status_code, 200)
            self.assertIn(kind, response.headers["content-type"])
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertTrue(response.content)
            self.assertNotIn("The <script> tag", response.text)
        self.assertEqual((await self.client.get("/gui.py")).status_code, 404)
        detail = await self.detail()
        self.assertEqual(detail["fields_identical"]["title"], "The <script> tag")
        self.assertEqual(detail["fields_updated"]["volume"], {"old": "", "new": "7"})
        self.assertEqual(detail["fields_conflict"]["journal"]["bibtex"], "Local")
        self.assertTrue(detail["reason"] and detail["proposals"]["journal"][0]["reason"])
        self.assertEqual(detail["evidence"]["dblp"]["reason"], "not queried")
        self.assertEqual(detail["automatic"], ["volume"])
        self.assertEqual(len(detail["messages"]), len(set(detail["messages"])))
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_both_bulk_routes_leave_even_a_single_conflict_pending(self):
        before = deepcopy(self.results)
        result = await self.post("accept_all_global")
        self.assertEqual(result["modified_count"], 1)
        self.assertEqual(result["entries"][0]["fields_conflict"], ["journal"])
        self.assertEqual(self.validator.applied, {"paper": {"volume": "7"}})
        self.assertIn(b"journal = {Local}", self.source.read_bytes())
        for route, data in (
            ("accept_all", {"entry_key": "paper"}),
            ("accept_all_global", {}),
        ):
            self.assertEqual((await self.post(route, **data))["modified_count"], 0)
        await self.post("save", 400, entry_key="paper", accepted_fields=["journal"])
        self.assertIn("journal", (await self.detail())["fields_conflict"])
        await self.post("restore", entry_key="paper", field="volume")
        self.assertEqual(self.source.read_bytes(), SOURCE)
        await self.post("accept_all", entry_key="paper")
        self.assertEqual(self.validator.applied, {"paper": {"volume": "7"}})
        self.assertEqual(self.results, before)

    async def test_only_explicit_verified_alternative_can_change_a_conflict(self):
        """Explicit provider choices round-trip the original and invalidate stale reviews."""
        detail = await self.detail()
        self.assertEqual(detail["field_source_options"]["journal"], ["crossref", "datacite"])
        await self.post("accept", **self.individual)
        self.assertEqual(self.source.read_bytes(), SOURCE)
        await self.post("save", **self.individual)
        self.assertEqual(self.source.read_bytes(), SOURCE.replace(b"{Local}", b"{NEW JOURNAL}"))
        self.assertEqual((await self.detail())["field_sources"]["journal"], "datacite")
        await self.post("save", 409, **self.individual)
        await self.post("restore", entry_key="paper", field="journal")
        self.assertEqual(self.source.read_bytes(), SOURCE)
        restored = await self.detail()
        self.assertNotEqual(restored.pop("revision"), detail.pop("revision"))
        self.assertEqual(restored, detail)

    async def test_reject_and_undo_do_not_write_or_revalidate(self):
        with patch.object(self.validator, "lookup", side_effect=AssertionError) as lookup:
            await self.post("save", entry_key="paper", rejected_fields=["volume"])
            self.assertEqual((await self.post("accept_all_global"))["modified_count"], 0)
            self.assertEqual((await self.detail())["rejected"], ["volume"])
            await self.post("restore", entry_key="paper", field="volume")
            await self.post("reject_all_global")
            self.assertEqual(
                (await self.post("accept_all", entry_key="paper"))["modified_count"], 0
            )
            self.assertEqual(self.source.read_bytes(), SOURCE)
            lookup.assert_not_called()

    async def test_invalid_or_ambiguous_selection_is_atomic(self):
        before = await self.detail()
        for payload in (
            {
                "accepted_fields": ["volume", "journal"],
                "selected_sources": {"journal": "datacite"},
            },
            {"accepted_fields": ["volume", "volume"]},
            {"accepted_fields": ["volume"], "rejected_fields": ["volume"]},
            {"accepted_fields": ["year"]},
            {"accepted_fields": ["volume"], "selected_sources": {"volume": "dblp"}},
            {"accepted_fields": ["volume"], "selected_sources": {"volume": 3}},
            {
                "accepted_fields": ["volume"],
                "selected_sources": {"journal": "crossref"},
            },
            {"accepted_fields": ["volume"], "value": "42"},
            {"accepted_fields": [{}]},
        ):
            with self.subTest(payload=payload):
                response = await self.client.post(
                    "/api/save", json={"entry_key": "paper", **payload}
                )
                self.assertIn(response.status_code, (400, 409))
        result = await self.client.post(
            "/api/save",
            content=b'{"entry_key":"x","entry_key":"paper","accepted_fields":["volume"]}',
        )
        self.assertEqual(result.status_code, 400)
        self.assertEqual(await self.detail(), before)
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_revalidation_blocks_every_mutation_and_preserves_preview(self):
        approval = dict(self.individual, selected_sources={"journal": "crossref"})
        await self.post("accept", **approval)
        staged = deepcopy(self.app.state.accepted_changes)
        before = await self.detail()

        def changed(entry, offline):
            records = evidence(entry, offline)
            for record in records.values():
                if record.status == "found":
                    record.data.update(journal="Other Journal", volume="9", pages="12--14")
            return records

        with patch.object(self.validator, "lookup", side_effect=changed):
            fresh = self.validator.validate_all(False)
        for route, payload in (
            ("save", approval),
            ("accept", {"entry_key": "paper", "accepted_fields": ["volume"]}),
            ("accept_all", {"entry_key": "paper"}),
            ("accept_all_global", {}),
            ("save", {"entry_key": "paper", "rejected_fields": ["volume"]}),
            ("reject_all_global", {}),
        ):
            with self.subTest(route=route, payload=payload):
                await self.post(route, 409, **payload)
                self.assertEqual(await self.detail(), before)
                self.assertEqual(self.app.state.accepted_changes, staged)
                self.assertEqual(self.validator.applied, {})
                self.assertEqual(self.source.read_bytes(), SOURCE)

        # Opening a new app with the old report cannot revive its approvals.
        self.client = self.client_for(create_gui_app(self.validator, self.results))
        await self.post("save", 409, **approval)
        await self.post("accept_all_global", 409)
        self.assertEqual(self.source.read_bytes(), SOURCE)
        self.client = self.client_for(create_gui_app(self.validator, list(fresh)))
        await self.post("save", **approval)
        self.assertEqual(self.validator.applied, {"paper": {"journal": "Other Journal"}})

    async def test_identical_revalidation_does_not_authorize_stale_undo(self):
        await self.post("save", **self.individual)
        await self.post("save", entry_key="paper", rejected_fields=["volume"])
        saved = self.source.read_bytes()
        before = await self.detail()
        with patch.object(self.validator, "lookup", side_effect=evidence):
            self.assertEqual(self.validator.validate_all(False), self.results)
        for field in ("journal", "volume"):
            await self.post("restore", 409, entry_key="paper", field=field)
        await self.post("accept_all_global", 409)
        self.assertEqual(await self.detail(), before)
        self.assertEqual(self.source.read_bytes(), saved)

    async def test_changed_proposal_or_provider_data_cannot_replace_reviewed_values(self):
        before = await self.detail()
        result = self.results[0]
        result.evidence["crossref"].data["volume"] = "99"
        await self.post("save", 409, **self.individual)
        self.assertEqual(await self.detail(), before)
        result.evidence["crossref"].data["volume"] = "7"
        next(p for p in result.decision.proposals if p.field == "volume").value = "99"
        await self.post("accept_all_global", 409)
        self.client = self.client_for(create_gui_app(self.validator, self.results))
        await self.post("accept_all", 409, entry_key="paper")
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_revalidation_lock_is_held_before_calling_writer(self):
        apply = self.validator.apply_changes

        def can_revalidate():
            if not self.validator._lock.acquire(blocking=False):
                return False
            self.validator._lock.release()
            return True

        def checked_apply(*args):
            with ThreadPoolExecutor(max_workers=1) as pool:
                self.assertFalse(pool.submit(can_revalidate).result(timeout=5))
            apply(*args)

        with patch.object(self.validator, "apply_changes", side_effect=checked_apply):
            await self.post("accept_all_global")
            await self.post("save", **self.individual)
            await self.post("restore", entry_key="paper", field="journal")

    async def test_stale_save_preserves_all_review_state(self):
        payload = dict(self.individual, selected_sources={"journal": "crossref"})
        await self.post("accept", **payload)
        staged = deepcopy(self.app.state.accepted_changes)
        before = await self.detail()
        self.source.write_bytes(b"external edit")
        await self.post("save", 409, **payload)
        await self.post("accept_all_global", 409)
        self.assertEqual(self.app.state.accepted_changes, staged)
        self.assertEqual(await self.detail(), before)
        self.assertEqual(self.source.read_bytes(), b"external edit")

    async def test_failed_save_and_restore_do_not_advance_state(self):
        before = await self.detail()
        with patch.object(self.validator, "apply_changes", side_effect=OSError("disk full")):
            await self.post(
                "save",
                500,
                entry_key="paper",
                accepted_fields=["volume"],
                rejected_fields=["journal"],
            )
        self.assertEqual(await self.detail(), before)
        await self.post("save", entry_key="paper", accepted_fields=["volume"])
        saved = await self.detail()
        self.source.write_bytes(b"other edit")
        await self.post("restore", 409, entry_key="paper", field="volume")
        self.assertEqual(await self.detail(), saved)
        self.assertEqual(self.source.read_bytes(), b"other edit")

    async def test_legacy_results_never_authorize_writes_or_assert_validity(self):
        result = SimpleNamespace(
            entry_key="paper",
            doi_valid=True,
            fields_conflict={"year": ("2025", "1980")},
        )
        self.client = self.client_for(create_gui_app(self.validator, [result]))
        detail = await self.detail()
        self.assertFalse(detail["doi_valid"])
        self.assertEqual(detail["fields_conflict"]["year"]["api"], "1980")
        self.assertEqual((await self.post("accept_all_global"))["modified_count"], 0)
        await self.post("save", 409, entry_key="paper", accepted_fields=["year"])
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_duplicate_and_incomplete_results_block_saves(self):
        self.client = self.client_for(create_gui_app(self.validator, self.results * 2))
        self.assertEqual((await self.client.get("/api/entry/paper")).status_code, 409)
        await self.post("accept_all_global", 409)
        self.results[0].evidence["dblp"] = Evidence("failed", reason="timeout")
        self.client = self.client_for(create_gui_app(self.validator, self.results))
        self.assertFalse((await self.detail())["automatic"])
        await self.post("save", 409, entry_key="paper", accepted_fields=["volume"])
        self.assertEqual(self.source.read_bytes(), SOURCE)

    async def test_cross_origin_bulk_post_is_refused(self):
        result = await self.client.post(
            "/api/accept_all_global", headers={"origin": "https://example.org"}
        )
        self.assertEqual(result.status_code, 403)
        self.assertEqual(self.source.read_bytes(), SOURCE)

    def test_local_startup_uses_the_review_in_memory(self):
        with patch("reference_validator.gui.uvicorn.run") as run, patch(
            "reference_validator.gui.threading.Timer"
        ) as timer:
            self.assertEqual(run_gui(self.validator, 8123), 0)
        self.assertIs(run.call_args.args[0].state.validator, self.validator)
        self.assertEqual(run.call_args.kwargs, {"host": "127.0.0.1", "port": 8123})
        timer.return_value.start.assert_called_once()
        timer.return_value.cancel.assert_called_once()
