"""Exercise review controls in headless Google Chrome with the real app and files."""

import os
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from reference_validator.gui import create_gui_app
from reference_validator.matching import Evidence
from reference_validator.validator import BibTeXValidator


REQUIRE_CHROME = os.environ.get("REFERENCE_VALIDATOR_REQUIRE_CHROME") == "1"
if REQUIRE_CHROME:
    from playwright.sync_api import expect, sync_playwright

ORIGIN = "http://localhost:8010"
FIRST_TITLE = "Office demand forecasting"
SECOND_TITLE = "Office ventilation measurements"
SOURCE = f"""@article{{demand,
  title = {{{FIRST_TITLE}}},
  author = {{Lee, Jane}},
  year = {{2025}},
  journal = {{Energy}},
  doi = {{10.1234/demand}}
}}
@article{{ventilation,
  title = {{{SECOND_TITLE}}},
  author = {{Kim, Jo}},
  year = {{2024}},
  journal = {{Energy}},
  doi = {{10.1234/ventilation}}
}}
"""


def confirmed(entry, offline):
    """Corroborate each publication and supply its missing volume."""
    data = {field: entry[field] for field in ("title", "author", "year", "journal", "doi")}
    data["volume"] = {"10.1234/demand": "7", "10.1234/ventilation": "9"}[entry["doi"]]
    return {"crossref": Evidence("found", data, method="doi", identifier=entry["doi"])}


@unittest.skipUnless(REQUIRE_CHROME, "set REFERENCE_VALIDATOR_REQUIRE_CHROME=1 to run Chrome tests")
class ReviewBrowserTests(unittest.TestCase):
    """Cover browser interactions and when they can affect the bibliography."""

    @classmethod
    def setUpClass(cls):
        """Require installed Google Chrome when the suite is enabled."""
        playwright = cls.enterClassContext(sync_playwright())
        cls.browser = playwright.chromium.launch(channel="chrome", headless=True)
        cls.addClassCleanup(cls.browser.close)

    def open_review(self, contents=SOURCE, destination_contents=None, *, restart_from=None, web_locks=True):
        """Serve a fresh validator and optionally reopen existing files with saved browser state."""
        if restart_from is None:
            directory = Path(self.enterContext(TemporaryDirectory()))
            self.source = directory / "original.bib"
            self.destination = directory / "reviewed.bib"
            self.source.write_bytes(contents.encode("utf-8"))
            if destination_contents is not None:
                self.destination.write_bytes(destination_contents)
        validator = BibTeXValidator(self.source, output_file=self.destination)
        self.enterContext(patch.object(validator, "lookup", side_effect=confirmed))
        results = validator.validate_all(show_progress=False)
        app = create_gui_app(validator, results, require_revision=True)
        client = self.enterContext(TestClient(app, base_url=ORIGIN))
        context = self.browser.new_context(
            viewport={"width": 1440, "height": 900}, service_workers="block", storage_state=restart_from
        )
        errors = []
        self.addCleanup(self.assertEqual, errors, [])
        self.addCleanup(context.close)

        def forward(route):
            """Keep the browser origin and mutation headers intact for the real API."""
            request = route.request
            if not request.url.startswith(ORIGIN + "/"):
                errors.append(f"Unexpected browser request {request.url}")
                route.abort()
                return
            path = request.url[len(ORIGIN):]
            headers = {
                name: value for name, value in request.headers.items()
                if name in {"content-type", "origin", "sec-fetch-site"}
            }
            response = client.request(request.method, path, headers=headers, content=request.post_data_buffer)
            if response.is_error:
                errors.append(f"{request.method} {path} returned {response.status_code}: {response.text}")
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

        context.route("**/*", forward)
        if not web_locks:
            context.add_init_script('Object.defineProperty(navigator, "locks", { value: undefined })')
        page = context.new_page()
        page.set_default_timeout(5_000)
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(ORIGIN + "/")
        self.library = page.get_by_role("complementary", name="Reference library")
        self.detail = page.get_by_role("main", name="Selected reference")
        self.search = page.get_by_role("searchbox", name="Search references")
        expect(self.search).to_be_visible()
        return page

    def test_enter_keeps_selection_after_tab_from_search_and_j(self):
        """Enter acts on the row reached by J after leaving the search box with Tab."""
        page = self.open_review()
        first = self.library.get_by_role("button", name=re.compile(FIRST_TITLE))
        second = self.library.get_by_role("button", name=re.compile(SECOND_TITLE))
        self.search.fill("office")
        expect(first).to_have_attribute("aria-current", "true")
        page.keyboard.press("Tab")
        page.keyboard.press("j")
        expect(second).to_have_attribute("aria-current", "true")
        expect(self.detail.get_by_role("heading", name=SECOND_TITLE)).to_be_visible()
        page.keyboard.press("Enter")
        expect(second).to_have_attribute("aria-current", "true")
        expect(self.detail.get_by_role("heading", name=SECOND_TITLE)).to_be_visible()

    def test_duplicate_errors_show_both_records_read_only(self):
        """The Errors filter exposes both source rows without a failed detail request."""
        contents = SOURCE.replace("@article{ventilation,", "@article{demand,")
        page = self.open_review(contents)
        page.get_by_role("button", name=re.compile(r"^Errors\b")).click()
        alert = page.get_by_role("alert").filter(has_text=re.compile(r"^read[ -]only", re.I))
        expect(alert).to_contain_text(re.compile(r"duplicate", re.I))
        expect(self.detail.get_by_role("heading", name="Duplicate citekey")).to_be_visible()
        for title, line in ((FIRST_TITLE, 1), (SECOND_TITLE, 8)):
            with self.subTest(title=title):
                row = self.library.get_by_role("button", name=re.compile(title))
                row.click()
                expect(row).to_have_attribute("aria-current", "true")
                declaration = self.detail.get_by_role("region", name=re.compile(rf"\bline {line}\b", re.I))
                expect(declaration.get_by_text(title, exact=True)).to_be_visible()
        expect(page.get_by_role("button", name=re.compile(r"^Retry\b"))).to_have_count(0)
        expect(page.get_by_role("button", name=re.compile(r"^Save queued\b"))).to_have_count(0)
        expect(page.get_by_role("button", name=re.compile(r"^Save\b"), disabled=False)).to_have_count(0)
        self.assertEqual(self.source.read_bytes(), contents.encode("utf-8"))
        self.assertFalse(self.destination.exists())

    def test_queue_results_and_queue_all_respect_different_scopes(self):
        """One search match queues one fill while the bibliography has two."""
        page = self.open_review()
        self.search.fill("demand")
        expect(self.library.get_by_role("button", name=re.compile(SECOND_TITLE))).to_have_count(0)
        results = page.get_by_role("button", name=re.compile(r"^Queue results\b.*\b1 field\b"))
        expect(results).to_be_enabled()
        results.click()
        expect(page.get_by_role("button", name=re.compile(r"^Save queued\b.*\b1 field\b"))).to_be_enabled()
        expect(self.library.get_by_role("button", name=re.compile(FIRST_TITLE))).to_contain_text("Queued")
        page.get_by_role("button", name="Clear queue", exact=True).click()
        page.get_by_role("button", name=re.compile(r"^Queue all\b.*\b2 fields\b")).click()
        expect(page.get_by_role("button", name=re.compile(r"^Save queued\b.*\b2 fields\b"))).to_be_enabled()
        expect(page.get_by_role("status").filter(has_text="1 hidden")).to_be_visible()
        page.get_by_role("button", name="Show all queued", exact=True).click()
        expect(self.library.get_by_role("button", name=re.compile(SECOND_TITLE))).to_contain_text("Queued")
        self.assertEqual(self.source.read_bytes(), SOURCE.encode("utf-8"))
        self.assertFalse(self.destination.exists())

    def test_two_tabs_cannot_replace_or_clear_each_others_drafts(self):
        """A concurrent decision must leave the first tab's saved queue recoverable."""
        first = self.open_review()
        other = first.context.new_page()
        other.goto(ORIGIN + "/")
        defer = other.get_by_role("button", name="Review later")
        expect(defer).to_be_enabled()
        first.get_by_role("button", name=re.compile(r"^Queue all\b")).click()
        expect(first.get_by_role("status").filter(has_text="2 fields in 2 references")).to_be_visible()
        defer.click()
        conflict = other.get_by_role("alert").filter(has_text="another tab")
        expect(conflict).to_be_visible()
        conflict.get_by_role("button", name="Reload").click()
        expect(other.get_by_role("status").filter(has_text="2 queued fields")).to_be_visible()
        first.get_by_role("button", name="Clear queue").click()
        other.get_by_role("button", name="Discard").click()
        expect(conflict).to_be_visible()
        self.assertFalse(self.destination.exists())

    def test_discard_without_web_locks_ignores_draft_and_allows_in_memory_choices(self):
        """Discard in a restarted review leaves an inaccessible saved draft and its rejection alone."""
        first = self.open_review()
        self.detail.get_by_role("button", name="Reject", exact=True).click()
        expect(self.detail.get_by_role("button", name="Undo rejection")).to_be_visible()
        stored = first.context.storage_state()

        reopened = self.open_review(restart_from=stored, web_locks=False)
        requests = []
        reopened.on("request", requests.append)
        prompt = reopened.get_by_role("status").filter(has_text="Resume browser draft?")
        expect(prompt).to_contain_text("1 rejected")
        prompt.get_by_role("button", name="Discard", exact=True).click()

        expect(prompt).to_be_hidden()
        warning = reopened.get_by_role("alert").filter(has_text="Could not clear the saved draft")
        expect(warning).to_contain_text("this tab")
        expect(self.detail.get_by_role("button", name="Reject", exact=True)).to_be_enabled()
        expect(self.detail.get_by_role("button", name="Undo rejection")).to_have_count(0)
        self.detail.get_by_role("button", name="Queue", exact=True).click()
        expect(reopened.get_by_role("status").filter(has_text="1 field in 1 reference")).to_be_visible()
        # Chrome can enumerate the same keys in a different order after a restart.
        current = reopened.context.storage_state()
        for state in (stored, current):
            for origin in state["origins"]:
                origin["localStorage"].sort(key=lambda item: item["name"])
        self.assertEqual(current, stored)
        self.assertFalse(any(
            request.method == "POST" and request.url.endswith("/api/resume") for request in requests
        ))
        self.assertEqual(self.source.read_bytes(), SOURCE.encode("utf-8"))
        self.assertFalse(self.destination.exists())

    def test_queue_in_old_tab_is_refused_after_save_empties_the_draft(self):
        """Saving the only queued field must invalidate a second tab with the same empty draft."""
        first = self.open_review()
        other = first.context.new_page()
        other.goto(ORIGIN + "/")
        other.get_by_role("button", name=re.compile(SECOND_TITLE)).click()
        expect(other.get_by_role("heading", name=SECOND_TITLE)).to_be_visible()
        queue = other.get_by_role("button", name="Queue", exact=True)
        expect(queue).to_be_enabled()
        self.detail.get_by_role("button", name="Queue", exact=True).click()
        first.get_by_role("button", name=re.compile(r"^Save queued\b")).click()
        first.get_by_role("button", name="Confirm save").click()
        expect(first.get_by_role("button", name="Undo save")).to_be_enabled()

        queue.click()
        conflict = other.get_by_role("alert").filter(has_text="another tab")
        expect(conflict).to_be_visible()
        expect(other.get_by_role("button", name="Show all queued")).to_have_count(0)
        conflict.get_by_role("button", name="Reload").click()
        other.get_by_role("button", name=re.compile(SECOND_TITLE)).click()
        queue.click()
        expect(other.get_by_role("status").filter(has_text="1 field in 1 reference")).to_be_visible()
        other.reload()
        expect(other.get_by_role("status").filter(has_text="1 queued field")).to_be_visible()
        self.assertNotIn(b"volume = {9}", self.destination.read_bytes())

    def test_old_tab_warns_after_queuing_during_confirmed_save(self):
        """A sibling's decision during an in-flight save must not keep its old review writable."""
        first = self.open_review(
            SOURCE.replace("doi = {10.1234/demand}\n", "doi = {10.1234/demand},\n  volume = {5}\n")
        )
        other = first.context.new_page()
        other.goto(ORIGIN + "/")
        second = other.get_by_role("button", name=re.compile(SECOND_TITLE))
        second.click()
        queue = other.get_by_role("button", name="Queue", exact=True)
        expect(queue).to_be_enabled()

        paused = []
        first.route("**/api/save", paused.append)
        self.detail.get_by_role("button", name="Save", exact=True).click()
        with first.expect_request("**/api/save"):
            first.get_by_role("button", name="Confirm save").click()
        queue.click()
        self.assertFalse(self.destination.exists())
        self.assertEqual(len(paused), 1)
        paused[0].fallback()
        expect(first.get_by_role("status").filter(has_text=re.compile(r"\bSaved\b"))).to_be_visible()
        self.assertIn(b"volume = {7}", self.destination.read_bytes())
        self.assertNotIn(b"volume = {9}", self.destination.read_bytes())

        defer = other.get_by_role("button", name="Review later")
        if defer.is_enabled():
            defer.click()
        conflict = other.get_by_role("alert").filter(has_text=re.compile(r"reload", re.I))
        expect(conflict.get_by_role("button", name="Reload")).to_be_visible()
        expect(second).not_to_contain_text("Deferred")

    def test_old_tab_warns_after_confirmed_save_with_identical_destination(self):
        """An unchanged file can still advance the review and invalidate an old tab's proposals."""
        candidate = SOURCE.replace(
            "doi = {10.1234/demand}\n", "doi = {10.1234/demand},\n  volume = {7}\n"
        ).encode("utf-8")
        first = self.open_review(destination_contents=candidate)
        other = first.context.new_page()
        other.goto(ORIGIN + "/")
        queue = other.get_by_role("button", name="Queue", exact=True)
        expect(queue).to_be_enabled()
        self.detail.get_by_role("button", name="Queue", exact=True).click()
        first.get_by_role("button", name=re.compile(r"^Save queued\b")).click()
        preview = first.get_by_role("dialog", name="Review BibTeX changes")
        expect(preview).to_contain_text("The destination already matches these changes.")
        preview.get_by_role("button", name="Confirm save").click()
        expect(first.get_by_role("button", name="Undo save")).to_be_enabled()
        self.assertEqual(self.destination.read_bytes(), candidate)

        if queue.is_enabled():
            queue.click()
        conflict = other.get_by_role("alert").filter(has_text=re.compile(r"reload", re.I))
        expect(conflict.get_by_role("button", name="Reload")).to_be_visible()
        expect(other.get_by_role("button", name="Show all queued")).to_have_count(0)

    def test_same_line_duplicate_rows_have_independent_positions(self):
        """A duplicate on the same line must not trap J or redirect a submission finding."""
        repeated = SOURCE.replace("@article{ventilation,", "@article{demand,").replace("\n", " ")
        third = SOURCE.split("@article{ventilation,")[1]
        page = self.open_review(repeated + "\n@article{third," + third)
        second = self.library.get_by_role("button", name=re.compile(SECOND_TITLE)).first
        self.library.get_by_role("button", name=re.compile(FIRST_TITLE)).click()
        page.keyboard.press("j")
        expect(second).to_have_attribute("aria-current", "true")
        expect(second).to_be_focused()
        page.keyboard.press("j")
        expect(self.library.get_by_role("button", name=re.compile("third"))).to_be_focused()
        page.get_by_role("button", name="Submission checks").click()
        findings = page.get_by_role("list", name="Duplicate citekeys")
        findings.get_by_role("button").nth(1).click()
        expect(second).to_have_attribute("aria-current", "true")
        expect(second).to_be_focused()

    def test_cancel_preserves_files_and_confirm_writes_separate_destination(self):
        """A real diff can be dismissed, and only confirmation writes the queued fill."""
        page = self.open_review()
        self.detail.get_by_role("button", name=re.compile(r"^Queue fills\b")).click()
        save = page.get_by_role("button", name=re.compile(r"^Save queued\b"))
        save.click()
        preview = page.get_by_role("dialog", name="Review BibTeX changes")
        expect(preview).to_contain_text("Writes to a separate file")
        expect(preview).to_contain_text(str(self.destination))
        expect(preview.get_by_label("BibTeX diff")).to_contain_text(re.compile(r"\+\s+volume = \{7\}"))
        self.assertFalse(self.destination.exists())
        preview.get_by_role("button", name="Cancel", exact=True).click()
        expect(preview).to_be_hidden()
        expect(save).to_be_enabled()
        expect(save).to_be_focused()
        page.keyboard.press("Enter")
        expect(preview).to_be_visible()
        page.keyboard.press("Escape")
        expect(preview).to_be_hidden()
        expect(save).to_be_focused()
        self.assertEqual(self.source.read_bytes(), SOURCE.encode("utf-8"))
        self.assertFalse(self.destination.exists())

        save.click()
        preview.get_by_role("button", name="Confirm save", exact=True).click()
        expect(page.get_by_role("status").filter(has_text=re.compile(r"\bSaved\b"))).to_be_visible()
        expect(preview).to_be_hidden()
        self.assertEqual(self.source.read_bytes(), SOURCE.encode("utf-8"))
        expected = SOURCE.replace("doi = {10.1234/demand}\n", "doi = {10.1234/demand},\n  volume = {7}\n")
        self.assertEqual(self.destination.read_bytes(), expected.encode("utf-8"))
