"""Offline integration of ordered validation and the shared save policy."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest.mock import patch

from reference_validator.matching import Decision, Evidence, Proposal, assess
from reference_validator.source import SourceError
from reference_validator.validator import BibTeXValidator

SOURCE = b"""% retain this
@article{one,
  title = {A study of {DNA}},
  author = {Lee, Jane},
  year = {2025},
  doi = {10.1234/one},
  journal = {Local Journal},
  mytag = {custom}
}
@misc{two, title={Second}, year={2024}}
"""


def lookup(fields, offline=False):
    if fields["ID"] == "two":
        return {"crossref": Evidence("absent")}
    data = {key: fields[key] for key in ("title", "author", "year", "doi")}
    data.update(journal="Other Journal", volume="7")
    return {"crossref": Evidence("found", data, method="doi", identifier=data["doi"])}


class ValidatorTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "input.bib"
        self.source.write_bytes(SOURCE)
        self.output = Path(directory.name) / "output.bib"

    def reviewed(self):
        validator = BibTeXValidator(self.source, self.output, update_bib=True)
        with patch.object(validator, "lookup", side_effect=lookup):
            validator.validate_all(show_progress=False)
        return validator

    def test_lint_aliases_never_reach_lookup_or_matching(self):
        validator = BibTeXValidator(self.source, offline=True)
        entry = {
            "ID": "alias",
            "ENTRYTYPE": "online",
            "date": "2024-01-01",
            "journaltitle": "Journal",
            "doi": "https://doi.org/10.1234/one",
            "eprint": "2412.12345v2",
            "url": "https://arxiv.org/abs/2412.12345v2",
        }
        original = entry.copy()
        with patch.object(validator, "lookup", return_value={}) as request:
            with patch("reference_validator.validator.assess", wraps=assess) as match:
                result = validator.validate_entry(entry)
        request.assert_called_once_with(original, offline=True)
        self.assertEqual(match.call_args.args[0], original)
        self.assertEqual(entry, original)
        self.assertEqual(result.entry_type, "online")
        self.assertEqual(result.normalized_entry.fields["year"], "2024")
        self.assertEqual(result.normalized_entry.fields["journal"], "Journal")
        self.assertEqual(result.normalized_entry.fields["doi"], "10.1234/one")

    def test_offline_validation_never_writes_and_resets_results(self):
        validator = BibTeXValidator(self.source, self.output, True, offline=True)
        stdout, stderr = StringIO(), StringIO()
        with patch("requests.sessions.Session.request", side_effect=AssertionError) as http:
            with redirect_stdout(stdout), redirect_stderr(stderr):
                validator.validate_all(max_workers=2)
                results = validator.validate_all(show_progress=False, max_workers=1)
        http.assert_not_called()
        self.assertEqual(stdout.getvalue(), "")
        self.assertIn("one", stderr.getvalue())
        self.assertEqual([r.line for r in results], [2, 10])
        self.assertEqual([r.decision.status for r in results], ["skipped", "skipped"])
        self.assertEqual(self.source.read_bytes(), SOURCE)
        self.assertFalse(self.output.exists())
        validator.save_updated_bib()
        self.assertEqual(self.output.read_bytes(), SOURCE)

    def test_each_missing_field_is_reported_once(self):
        validator = BibTeXValidator(self.source, offline=True)
        article = validator.db.entries[0]
        for extra, missing in (
            ({}, ["volume", "pages"]),
            ({"volume": "7"}, ["pages"]),
            ({"pages": "1--4"}, ["volume"]),
            ({"volume": "7", "pages": "1--4"}, []),
        ):
            with self.subTest(extra=extra):
                result = validator.validate_entry(dict(article, **extra))
                self.assertEqual([m.field for m in result.lint_messages], missing)
                self.assertEqual(len(result.warnings), len(missing))
        book = validator.validate_entry(dict(article, ENTRYTYPE="inbook"))
        self.assertEqual(book.fields_missing, ["chapter", "pages"])
        self.assertEqual(book.warnings, [])

    def test_all_workers_counted_and_incomplete_save_blocked(self):
        validator = BibTeXValidator(self.source, self.output, True)
        with self.assertRaises(SourceError):
            validator.save_updated_bib()
        second = Event()

        def reordered(fields, offline):
            if fields["ID"] == "one":
                self.assertTrue(second.wait(timeout=5))
                return lookup(fields)
            second.set()
            raise RuntimeError("worker failed")

        with patch.object(validator, "lookup", side_effect=reordered):
            results = validator.validate_all(False, 2)
        self.assertEqual([r.entry_key for r in results], ["one", "two"])
        self.assertEqual([r.failed for r in results], [False, True])
        self.assertIn("worker failed", results[1].errors[0])
        for operation in (
            validator.apply_automatic,
            lambda: validator.apply_changes({"one": {"volume": ""}}),
        ):
            with self.assertRaises(SourceError):
                operation()
        self.assertFalse(self.output.exists())

    def test_bulk_fill_individual_conflict_and_undo_are_cumulative(self):
        validator = self.reviewed()
        result = validator.results[0]
        before = list(result.decision.proposals)
        self.assertEqual(result.fields_updated, {"volume": "7"})
        self.assertEqual(result.fields_conflict, {"journal": ("Local Journal", "Other Journal")})
        with self.assertRaises(SourceError):
            validator.apply_changes({"one": {"journal": "", "volume": ""}})
        self.assertFalse(self.output.exists())
        validator.apply_automatic("two")
        self.assertEqual(validator.applied, {})
        validator.save_updated_bib()
        saved = self.output.read_bytes()
        self.assertIn(b"Local Journal", saved)
        self.assertIn(b"mytag = {custom}", saved)
        self.assertEqual(validator.applied, {"one": {"volume": "7"}})
        validator.apply_automatic()
        self.assertEqual(self.output.read_bytes(), saved)
        validator.apply_changes({"one": {"journal": "crossref"}})
        self.assertEqual(validator.db.entries[0]["journal"], "Other Journal")
        self.assertEqual(validator.db.entries[0]["volume"], "7")
        validator.apply_changes({}, {"one": ["journal"]})
        self.assertEqual(self.output.read_bytes(), saved)
        validator.apply_changes({}, {"one": ["volume"]})
        self.assertEqual(self.output.read_bytes(), SOURCE)
        self.assertEqual(validator.applied, {})
        self.assertEqual(result.decision.proposals, before)
        self.assertEqual(self.source.read_bytes(), SOURCE)

    def test_explicit_source_selects_only_a_permitted_value(self):
        validator = BibTeXValidator(self.source, self.output)
        choices = [
            Proposal("journal", "Local Journal", "Default", "crossref", "matched", False, True),
            Proposal("journal", "Local Journal", "Other", "datacite", "matched", False, True),
            Proposal("journal", "Local Journal", "Unknown", "dblp", "search", False, False),
        ]

        def decide(entry, evidence):
            if entry["ID"] == "one":
                return Decision("confirmed", "matched", proposals=choices)
            return assess(entry, evidence)

        with patch.object(validator, "lookup", side_effect=lookup):
            with patch("reference_validator.validator.assess", side_effect=decide):
                first, _ = validator.validate_all(False)
        self.assertEqual(first.field_source_options["journal"], ["crossref", "datacite"])
        with self.assertRaises(SourceError):
            validator.apply_changes({"one": {"journal": "dblp"}})
        self.assertFalse(self.output.exists())
        validator.apply_changes({"one": {"journal": "datacite"}})
        self.assertEqual(validator.db.entries[0]["journal"], "Other")
        validator.apply_changes({}, {"one": ["journal"]})
        validator.apply_changes({"one": {"journal": ""}})
        self.assertEqual(validator.db.entries[0]["journal"], "Default")

    def test_mutating_returned_proposals_cannot_change_authorized_writes(self):
        validator = self.reviewed()
        validator.apply_automatic()
        saved = self.output.read_bytes()
        result = validator.results[0]
        next(p for p in result.decision.proposals if p.field == "journal").value = "Unreviewed"
        for operation in (
            validator.apply_automatic,
            lambda: validator.apply_changes({"one": {"journal": "crossref"}}),
            lambda: validator.apply_changes({}, {"one": ["volume"]}),
        ):
            with self.assertRaises(SourceError):
                operation()
        self.assertEqual(validator.applied, {"one": {"volume": "7"}})
        self.assertEqual(self.output.read_bytes(), saved)

    def test_interrupted_restore_keeps_last_successful_save(self):
        validator = self.reviewed()
        validator.apply_automatic()
        saved = self.output.read_bytes()
        saved_db = validator.db
        with patch("os.replace", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                validator.apply_changes({}, {"one": ["volume"]})
        self.assertEqual(self.output.read_bytes(), saved)
        self.assertIs(validator.db, saved_db)
        self.assertEqual(validator.applied, {"one": {"volume": "7"}})

    def test_provider_failure_blocks_writes_without_losing_evidence(self):
        validator = BibTeXValidator(self.source, self.output)

        def partial(fields, offline):
            if fields["ID"] == "two":
                return {"dblp": Evidence("failed", reason="timeout")}
            return lookup(fields)

        with patch.object(validator, "lookup", side_effect=partial):
            first, second = validator.validate_all(False)
        self.assertEqual(first.decision.status, "confirmed")
        self.assertFalse(second.failed)
        self.assertEqual(second.evidence["dblp"].reason, "timeout")
        with self.assertRaises(SourceError):
            validator.save_updated_bib(force=True)
        self.assertFalse(self.output.exists())

    def test_duplicate_keys_report_both_positions_and_block_writes(self):
        self.source.write_bytes(SOURCE.replace(b"misc{two", b"misc{one"))
        validator = BibTeXValidator(self.source, self.output, offline=True)
        results = validator.validate_all(False)
        self.assertTrue(validator.issues)
        self.assertEqual([(r.entry_key, r.line) for r in results], [("one", 2), ("one", 10)])
        with self.assertRaises(SourceError):
            validator.apply_automatic()
        self.assertFalse(self.output.exists())

    def test_rejection_and_stale_destination_do_not_advance_state(self):
        validator = self.reviewed()
        for invalid in (
            {"one": {"volume": "unknown"}},
            {"one": {"year": ""}},
            {"other": {"volume": ""}},
            {"two": {"volume": ""}},
        ):
            with self.subTest(invalid=invalid), self.assertRaises(SourceError):
                validator.apply_changes(invalid)
        self.assertFalse(self.output.exists())
        validator.apply_changes({"one": {"volume": ""}})
        saved_db = validator.db
        self.output.write_bytes(b"external edit")
        with self.assertRaises(SourceError):
            validator.apply_changes({"one": {"journal": ""}})
        self.assertEqual(self.output.read_bytes(), b"external edit")
        self.assertIs(validator.db, saved_db)
        self.assertEqual(validator.applied, {"one": {"volume": "7"}})

    def test_parallel_gui_saves_keep_both_edits(self):
        validator = self.reviewed()
        with ThreadPoolExecutor(max_workers=2) as pool:
            list(
                pool.map(
                    validator.apply_changes,
                    [
                        {"one": {"volume": ""}},
                        {"one": {"journal": ""}},
                    ],
                )
            )
        self.assertEqual(validator.applied, {"one": {"volume": "7", "journal": "Other Journal"}})
        self.assertIn(b"Other Journal", self.output.read_bytes())
        self.assertIn(b"volume", self.output.read_bytes())
