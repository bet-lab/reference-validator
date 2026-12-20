"""Exercise CLI review in process, with deterministic provider delays and no sockets."""

import unittest
from concurrent.futures import CancelledError, ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import Mock, patch

from fastapi.testclient import TestClient

from reference_validator.cli import main
from reference_validator.live import create_live_app
from reference_validator.matching import Evidence
from reference_validator.source import SourceError
from reference_validator.validator import BibTeXValidator

SOURCE = b"""@article{slow, title={Slow}, doi={10.1234/slow}}
@article{fast, title={Fast}, author={Lee, Jane}, year={2025}, doi={10.1234/fast}}
"""


def confirmed(entry):
    """Return corroborating provider fields and a missing volume eligible for acceptance."""
    data = {k: entry[k] for k in ("title", "author", "year", "doi")}
    return {
        "crossref": Evidence("found", dict(data, volume="7"), method="doi", identifier=data["doi"])
    }


class LiveReviewTests(unittest.TestCase):
    """Check live and final review behavior through the same routes as the browser."""

    def setUp(self):
        """Keep every write and validation tied to a fresh on-disk source."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "papers.bib"
        self.source.write_bytes(SOURCE)

    def wait_for_progress(self, client, completed, running):
        """Poll the same cheap endpoint as the browser until the expected snapshot exists."""
        expected = {"running": running, "completed": completed, "total": 2}
        deadline = monotonic() + 3
        while True:
            response = client.get("/api/progress")
            self.assertEqual(response.status_code, 200, response.text)
            if response.json() == expected:
                return expected
            if monotonic() > deadline:
                self.fail(f"Expected {expected}, last progress was {response.json()}")

    def run_cli(self, inspect, *options):
        """Run the real CLI and ASGI lifespan, replacing the socket and browser boundaries."""

        def serve(app, host, port):
            """Bind the test client to the requested loopback address."""
            self.assertEqual((host, port), ("127.0.0.1", 8123))
            with TestClient(app, base_url=f"http://{host}:{port}") as client:
                inspect(client)

        with patch("reference_validator.gui.uvicorn.run", serve), patch(
            "reference_validator.gui.webbrowser.open"
        ):
            self.assertEqual(
                main([str(self.source), "--gui", "--port", "8123", "--no-progress", *options]), 0
            )

    def test_local_lint_and_out_of_order_updates_before_verified_save(self):
        """A slow first lookup must not hold up reading, progress, or immediate write refusal."""
        release = Event()
        self.addCleanup(release.set)

        def lookup(entry, offline):
            """Keep the first entry unresolved until the browser has read the second one."""
            if entry["ID"] == "slow":
                if not release.wait(5):
                    raise RuntimeError("Review did not open")
                return {"crossref": Evidence("absent")}
            return confirmed(entry)

        def inspect(client):
            """Check source order, read-only snapshots, revision turnover, and real saving."""
            try:
                progress = self.wait_for_progress(client, 1, True)
                self.assertEqual(
                    client.get("/api/progress", headers={"host": "other.test"}).status_code, 400
                )
                review = client.get("/api/entries").json()
                self.assertEqual(review["progress"], progress)
                self.assertEqual([r["key"] for r in review["entries"]], ["slow", "fast"])
                self.assertEqual(
                    [r["status"] for r in review["entries"]], ["checking", "confirmed"]
                )
                slow = client.get("/api/entry/slow").json()
                self.assertEqual(slow["original_values"]["title"], "Slow")
                self.assertTrue(slow["messages"])
                self.assertEqual(slow["line"], 1)
                fast = client.get("/api/entry/fast").json()
                self.assertIn("volume", fast["fields_updated"])
                self.assertFalse(fast["automatic"])
                old = {"revision": review["revision"]}
                selected = {"entry_key": "fast", "accepted_fields": ["volume"]}
                routes = {
                    "accept_all_global": {},
                    "reject_all_global": {},
                    "accept_all": {"entry_key": "fast"},
                    "restore": {"entry_key": "fast", "field": "volume"},
                    "accept": selected,
                    "save": selected,
                    "batch": {
                        "changes": [{"entry_key": "fast", "field": "volume", "source": "crossref"}]
                    },
                }
                for route, payload in routes.items():
                    self.assertEqual(
                        client.post("/api/" + route, json={**payload, **old}).status_code, 409
                    )
                self.assertEqual(self.source.read_bytes(), SOURCE)
            finally:
                release.set()
            done = self.wait_for_progress(client, 2, False)
            final = client.get("/api/entries").json()
            self.assertEqual(final["progress"], done)
            self.assertNotEqual(final["revision"], old["revision"])
            self.assertEqual([r["key"] for r in final["entries"]], ["slow", "fast"])
            for route, payload in routes.items():
                for stale in (old, {}):
                    self.assertEqual(
                        client.post("/api/" + route, json={**payload, **stale}).status_code, 409
                    )
            self.assertEqual(self.source.read_bytes(), SOURCE)
            response = client.post("/api/accept_all_global", json={"revision": final["revision"]})
            self.assertEqual(response.status_code, 200, response.text)
            self.assertIn(b"volume", self.source.read_bytes())

        with patch.object(BibTeXValidator, "lookup", side_effect=lookup):
            self.run_cli(inspect, "--workers", "2")

    def test_offline_opens_complete_and_never_requests_metadata(self):
        """Local-only users can read final diagnostics without a provider or polling."""

        def inspect(client):
            """Require a complete first snapshot and explicit skipped evidence."""
            listing = client.get("/api/entries").json()
            self.assertTrue(listing["offline"])
            self.assertEqual(listing["progress"], self.wait_for_progress(client, 2, False))
            self.assertEqual([r["status"] for r in listing["entries"]], ["skipped", "skipped"])
            self.assertTrue(client.get("/api/entry/slow").json()["lint_messages"])

        with patch("requests.sessions.Session.request", side_effect=AssertionError) as network:
            self.run_cli(inspect, "--offline")
            network.assert_not_called()

    def test_failed_entry_keeps_lint_and_blocks_final_save(self):
        """A crashed worker counts as finished while the whole review remains read-only."""

        def lookup(entry, offline):
            """Fail one entry while returning an eligible fill on the other."""
            if entry["ID"] == "slow":
                raise RuntimeError("worker stopped")
            return confirmed(entry)

        def inspect(client):
            """Ensure failure details survive publication and protect the original file."""
            self.wait_for_progress(client, 2, False)
            listing = client.get("/api/entries").json()
            self.assertTrue(listing["issues"])
            slow = client.get("/api/entry/slow").json()
            self.assertTrue(slow["lint_messages"])
            self.assertTrue(slow["failed"])
            self.assertIn("worker stopped", str(slow["messages"]))
            self.assertEqual(
                client.post(
                    "/api/accept_all_global", json={"revision": listing["revision"]}
                ).status_code,
                409,
            )
            self.assertEqual(self.source.read_bytes(), SOURCE)

        with patch.object(BibTeXValidator, "lookup", side_effect=lookup):
            self.run_cli(inspect)

    def test_aborted_validation_stops_polling_and_preserves_local_rows(self):
        """A startup failure before any worker finishes cannot leave a perpetual spinner."""

        def inspect(client):
            """Expose a usable read-only review, without leaking exception text to the page."""
            self.wait_for_progress(client, 0, False)
            listing = client.get("/api/entries").json()
            self.assertFalse(listing["progress"]["running"])
            self.assertTrue(listing["issues"])
            self.assertNotIn("internal exception", str(listing))
            self.assertFalse(any(row["checking"] for row in listing["entries"]))
            self.assertTrue(client.get("/api/entry/slow").json()["lint_messages"])
            self.assertEqual(
                client.post(
                    "/api/reject_all_global", json={"revision": listing["revision"]}
                ).status_code,
                409,
            )

        with patch.object(
            BibTeXValidator, "validate_all", side_effect=RuntimeError("internal exception")
        ):
            for options in ([], ["--offline"]):
                with self.subTest(options=options):
                    self.run_cli(inspect, *options)

    def test_shutdown_skips_queued_entries_and_invalidates_partial_run(self):
        """Closing a single-worker review while busy cannot begin the next entry."""
        entered, release = Event(), Event()
        lookups = []

        def lookup(entry, offline):
            """Hold the first lookup open through server shutdown."""
            lookups.append(entry["ID"])
            entered.set()
            release.wait(4)
            return {"crossref": Evidence("absent")}

        validator = BibTeXValidator(str(self.source))
        with patch.object(validator, "lookup", side_effect=lookup):
            try:
                with TestClient(create_live_app(validator, max_workers=1)) as client:
                    self.assertTrue(entered.wait(2))
                    self.wait_for_progress(client, 0, True)
                    self.assertTrue(client.get("/api/entry/fast").json()["checking"])
            finally:
                release.set()
            # The writer and validator serialize on the same lock. This waits for
            # cancellation to settle without coupling the test to thread names.
            with self.assertRaises(SourceError):
                validator.apply_automatic()
        self.assertEqual(lookups, ["slow"])
        self.assertEqual(self.source.read_bytes(), SOURCE)

    def test_cancellation_interrupts_provider_cooldown_before_retry(self):
        """Cancellation must wake a rate-limited worker without another request."""
        waiting = Event()

        class Stop(Event):
            """Make entry into a provider backoff observable without a real timeout."""

            def wait(self, timeout=None):
                """Signal the first positive cooldown before waiting for cancellation."""
                if timeout and timeout > 0:
                    waiting.set()
                return super().wait(timeout)

        validator = BibTeXValidator(str(self.source))
        stop = Stop()
        response = Mock(status_code=429, headers={"Retry-After": "3"})
        with patch("reference_validator.providers.requests.get", return_value=response) as requests:
            with ThreadPoolExecutor(max_workers=1) as pool:
                run = pool.submit(validator.validate_all, False, 1, cancel=stop)
                try:
                    self.assertTrue(waiting.wait(2))
                finally:
                    stop.set()
                with self.assertRaises(CancelledError):
                    run.result(timeout=1)
        urls = [call.args[0] for call in requests.call_args_list]
        self.assertTrue(urls)
        self.assertEqual(len(urls), len(set(urls)))
        self.assertTrue(all("slow" in url for url in urls))

    def test_cancelling_on_last_callback_cannot_authorize_a_save(self):
        """The final progress callback must not commit a run after its review is closed."""
        validator = BibTeXValidator(str(self.source), offline=True)
        stop = Event()
        seen = []

        def observe(index, result):
            """Close the review as soon as all entries have arrived."""
            seen.append(index)
            if len(seen) == 2:
                stop.set()

        with self.assertRaises(CancelledError):
            validator.validate_all(False, on_result=observe, cancel=stop)
        with self.assertRaises(SourceError):
            validator.apply_automatic()

    def test_progress_observer_cannot_change_a_later_save(self):
        """Editing a published progress value must not grant a new field choice."""
        validator = BibTeXValidator(str(self.source))

        def observe(index, result):
            """Change the observer's copy of each provider proposal."""
            for proposal in result.decision.proposals:
                proposal.value = "unreviewed"

        def lookup(entry, offline):
            """Offer one authorized missing field and leave the other record alone."""
            return confirmed(entry) if entry["ID"] == "fast" else {}

        with patch.object(validator, "lookup", side_effect=lookup):
            validator.validate_all(False, on_result=observe)
        validator.apply_automatic()
        self.assertEqual(validator.applied, {"fast": {"volume": "7"}})
        self.assertNotIn(b"unreviewed", self.source.read_bytes())
