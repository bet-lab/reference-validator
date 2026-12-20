"""Exercise validation CLI and direct reports without live provider lookups."""

import json
import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reference_validator.citations import check_citations
from reference_validator.cli import main
from reference_validator.matching import Decision, Evidence, Proposal
from reference_validator.validator import BibTeXValidator, ValidationResult

_BIB = b"@article{paper, title={A Paper}, author={Lee, A.}, journal={AI}, year={2025}}\n"


class CliTests(unittest.TestCase):
    """Run real offline validations against a private bibliography."""

    def setUp(self):
        """Create a fresh bibliography and forbid requests from every test."""
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)
        self.source = self.directory / "bibtex_paper.bib"
        self.source.write_bytes(_BIB)
        network = patch(
            "requests.sessions.Session.request", side_effect=AssertionError("network request")
        )
        self.network = network.start()
        self.addCleanup(network.stop)

    def tearDown(self):
        """Assert that no code path attempted an external metadata request."""
        self.network.assert_not_called()

    def run_cli(self, *options):
        """Capture the process-facing result from the normal CLI boundary."""
        err = StringIO()
        out = StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = main([str(self.source), *map(str, options)])
        return status, out.getvalue(), err.getvalue()

    def test_json_is_stable_and_progress_uses_stderr(self):
        """Parse one repeatable JSON document while retaining progress output."""
        code, first, stderr = self.run_cli("--offline", "--json", "--workers", 1)
        self.assertEqual(code, 0, stderr)
        self.assertIn("paper", stderr)
        report = json.loads(first)
        self.assertEqual(report["schema_version"], 1)
        self.assertEqual(report["summary"]["total_entries"], 1)
        self.assertTrue(report["entries"][0]["evidence"])
        self.assertEqual(
            {item["status"] for item in report["entries"][0]["evidence"].values()},
            {"skipped"},
        )
        code, second, stderr = self.run_cli("--offline", "--json", "--workers", 2, "--no-progress")
        self.assertEqual((code, stderr), (0, ""))
        self.assertEqual(first, second)
        self.assertEqual(self.source.read_bytes(), _BIB)

    def test_json_report_preserves_prefix_and_leaves_stdout_empty(self):
        """Send the selected format to the effective report path exactly once."""
        requested = self.directory / "check.json"
        code, stdout, stderr = self.run_cli("--offline", "--json", "--report", requested)
        self.assertEqual(code, 0, stderr)
        self.assertEqual(stdout, "")
        self.assertFalse(requested.exists())
        data = json.loads((self.directory / "bibtex_check.json").read_text())
        self.assertEqual(data["entries"][0]["key"], "paper")

    def test_strict_distinguishes_undefined_citations_from_incomplete_checks(self):
        """Return findings for undefined keys and incomplete for broken artifacts."""
        parenthesized = _BIB.replace(b"@article{", b"@article(").replace(b"}}\n", b"})\n")
        self.source.write_bytes(parenthesized)
        artifact = self.directory / "paper.aux"
        artifact.write_text("\\citation{paper,missing,*}\n")
        code, stdout, _ = self.run_cli("--offline", "--strict", "--json", "--citations", artifact)
        self.assertEqual(code, 3)
        data = json.loads(stdout)
        self.assertEqual(data["citations"]["undefined"], ["missing"])
        self.assertFalse(data["incomplete"])
        code, text, _ = self.run_cli("--offline", "--citations", artifact)
        self.assertEqual(code, 0)
        self.assertIn("Undefined citations: missing", text)
        artifact.write_text("\\citation{unfinished\n")
        code, stdout, _ = self.run_cli("--offline", "--strict", "--json", "--citations", artifact)
        self.assertEqual(code, 4)
        self.assertTrue(json.loads(stdout)["incomplete"])

    def test_unusable_citation_file_is_explained_on_stderr(self):
        """Print the citation error once on stderr in every report form that sets the status."""
        malformed = self.directory / "paper.aux"
        malformed.write_text("\\citation{unfinished\n")
        missing = self.directory / "missing.bcf"
        report = self.directory / "bibtex_report.txt"
        json_report = self.directory / "bibtex_report.json"
        cases = (
            (("--json",), 1),
            (("--strict", "--json"), 4),
            (("--json", "--report", json_report), 1),
            ((), 1),
            (("--report", report), 1),
        )
        for artifact in (malformed, missing):
            error = check_citations(artifact, ["paper"]).error
            self.assertTrue(error)
            for options, expected in cases:
                with self.subTest(artifact=artifact.name, options=options):
                    code, stdout, stderr = self.run_cli(
                        "--offline", "--no-progress", "--citations", artifact, *options
                    )
                    self.assertEqual(code, expected)
                    errors = [line for line in stderr.splitlines() if line.startswith("Error:")]
                    self.assertEqual(errors, [f"Error: Citation check incomplete: {error}"])
                    delivered = options[-1].read_text() if "--report" in options else stdout
                    if "--report" in options:
                        self.assertEqual(stdout, "")
                    if "--json" in options:
                        self.assertEqual(json.loads(delivered)["citations"]["error"], error)
                    else:
                        self.assertIn(f"Citation check incomplete: {error}", delivered)

    def test_citation_error_is_explained_when_the_report_write_fails(self):
        """Keep every diagnostic when the report write fails after a refused update.

        The destination bibliography and the externally edited report stay as they were.
        """
        artifact = self.directory / "paper.aux"
        artifact.write_text("\\citation{unfinished\n")
        expected = check_citations(artifact, ["paper"]).error
        self.assertTrue(expected)
        destination = self.directory / "updated.bib"
        destination.write_bytes(b"% keep me\n")
        report = self.directory / "bibtex_report.txt"
        report.write_bytes(b"original report")
        validate_all = BibTeXValidator.validate_all

        def edit_then_validate(validator, **kwargs):
            """Simulate a report edit while validation is in flight."""
            report.write_bytes(b"external edit")
            return validate_all(validator, **kwargs)

        with patch.object(BibTeXValidator, "validate_all", edit_then_validate):
            code, _, stderr = self.run_cli(
                "--offline",
                "--no-progress",
                "--citations",
                artifact,
                "--report",
                report,
                "--update",
                "--output",
                destination,
            )
        self.assertEqual(code, 1)
        errors = [line for line in stderr.splitlines() if line.startswith("Error:")]
        self.assertEqual(
            errors[:2],
            [
                "Error: Bibliography update refused because validation is incomplete.",
                f"Error: Citation check incomplete: {expected}",
            ],
        )
        self.assertEqual(len(errors), 3)
        self.assertIn("changed since", errors[2])
        self.assertEqual(report.read_bytes(), b"external edit")
        self.assertEqual(destination.read_bytes(), b"% keep me\n")
        self.assertEqual(self.source.read_bytes(), _BIB)

    def test_strict_flags_a_missing_field_with_conflicting_candidates(self):
        """Treat a proposal that requires a choice as actionable in strict mode."""
        alternatives = [{"title": "Second result"}]
        result = ValidationResult(
            entry_key="paper",
            evidence={"scholar": Evidence("found", alternatives=alternatives)},
            decision=Decision(
                "confirmed",
                "DOI and title agree",
                proposals=[
                    Proposal("publisher", "", "A", "crossref", "Providers disagree", False, True)
                ],
            ),
        )
        with patch.object(BibTeXValidator, "validate_entry", return_value=result):
            code, stdout, _ = self.run_cli("--strict", "--json")
        self.assertEqual(code, 3)
        self.assertEqual(
            json.loads(stdout)["entries"][0]["evidence"]["scholar"]["alternatives"],
            alternatives,
        )

    def test_provider_failures_preserve_destination_and_explain_review(self):
        """Display distinctions and keep an existing destination when checking fails."""
        evidence = {
            "crossref": Evidence("failed", reason="lookup timed out"),
            "datacite": Evidence("absent", reason="identifier not found"),
            "arxiv": Evidence("skipped", reason="no identifier"),
        }
        decision = Decision(
            "review",
            "Title requires review",
            proposals=[
                Proposal(
                    "title", "A Paper", "Other title", "datacite", "Different title", False, True
                )
            ],
        )
        result = ValidationResult(entry_key="paper", evidence=evidence, decision=decision)
        output = self.directory / "updated.bib"
        output.write_bytes(b"existing file")
        with patch.object(BibTeXValidator, "validate_entry", return_value=result):
            code, report, stderr = self.run_cli("--strict", "--update", "--output", output)
        self.assertEqual(code, 4)
        self.assertIn("refused", stderr)
        for message in (
            "Decision: review",
            "Title requires review",
            "crossref: failed",
            "datacite: absent",
            "arxiv: skipped",
            "datacite, selectable",
            "Different title",
        ):
            self.assertIn(message, report)
        self.assertEqual(output.read_bytes(), b"existing file")
        self.assertEqual(self.source.read_bytes(), _BIB)

    def test_citation_file_is_protected_from_effective_paths_and_aliases(self):
        """Refuse direct and aliased destinations before starting validation."""
        citation = self.directory / "bibtex_paper.aux"
        citation_bytes = b"\\citation{paper}\n"
        citation.write_bytes(citation_bytes)
        symlink = self.directory / "bibtex_symlink.aux"
        symlink.symlink_to(citation)
        hardlink = self.directory / "bibtex_hardlink.aux"
        os.link(citation, hardlink)
        with patch.object(BibTeXValidator, "validate_all") as validate:
            for option, path in (
                ("--report", self.directory / "paper.aux"),
                ("--report", symlink),
                ("--report", hardlink),
                ("--output", citation),
                ("--output", symlink),
                ("--output", hardlink),
            ):
                with self.subTest(option=option, path=path):
                    code, _, stderr = self.run_cli(
                        "--offline",
                        "--update",
                        "--citations",
                        citation,
                        option,
                        path,
                    )
                    self.assertEqual(code, 2, stderr)
                    self.assertEqual(citation.read_bytes(), citation_bytes)
        validate.assert_not_called()

    def test_direct_report_cannot_replace_source_or_configured_output(self):
        """Keep direct library reporting subject to the CLI path rules."""
        output = self.directory / "bibtex_updated.bib"
        output.write_bytes(b"existing output")
        validator = BibTeXValidator(str(self.source), str(output), offline=True)
        validator.validate_all(show_progress=False, max_workers=1)
        for path in (self.directory / "paper.bib", self.directory / "updated.bib"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    validator.generate_report(str(path))
        self.assertEqual(self.source.read_bytes(), _BIB)
        self.assertEqual(output.read_bytes(), b"existing output")

    def test_explicit_offline_update_creates_the_requested_copy(self):
        """Use the ordinary application path without modifying the input."""
        output = self.directory / "updated.bib"
        code, report, stderr = self.run_cli("--offline", "--update", "--output", output)
        self.assertEqual(code, 0, stderr)
        self.assertIn("Total entries: 1", report)
        self.assertEqual(output.read_bytes(), _BIB)
        self.assertEqual(self.source.read_bytes(), _BIB)

    def test_no_entries_preserve_nonempty_output_and_report_missing_marker(self):
        """Separate refused saves from incomplete source checks."""
        output = self.directory / "existing.bib"
        for data, expected in ((b"", 1), (b"% notes\n", 1), (b"article{lost,title={T}}\n", 4)):
            with self.subTest(data=data):
                self.source.write_bytes(data)
                output.write_bytes(_BIB)
                code, stdout, stderr = self.run_cli(
                    "--offline", "--strict", "--json", "--update", "--output", output
                )
                self.assertEqual(code, expected, stderr)
                self.assertEqual(output.read_bytes(), _BIB)
                self.assertEqual(self.source.read_bytes(), data)
                report = json.loads(stdout)
                if expected == 4:
                    self.assertIn("missing @", report["issues"][0])
                else:
                    self.assertIn("no entries", stderr)
                    self.assertFalse(report["incomplete"])

    def test_missing_report_parent_blocks_update_before_validation(self):
        """Reject an unusable report destination before changing either file."""
        output = self.directory / "updated.bib"
        output.write_bytes(b"existing output")
        with patch.object(BibTeXValidator, "validate_all") as validate:
            code, _, stderr = self.run_cli(
                "--offline",
                "--update",
                "--output",
                output,
                "--report",
                self.directory / "missing" / "report.txt",
            )
        self.assertEqual(code, 2)
        self.assertIn("report parent", stderr)
        validate.assert_not_called()
        self.assertEqual(output.read_bytes(), b"existing output")
        self.assertEqual(self.source.read_bytes(), _BIB)

    def test_report_refuses_changes_made_during_validation(self):
        """Preserve an external edit that occurs between preflight and writing."""
        report = self.directory / "bibtex_report.txt"
        report.write_bytes(b"original report")
        validate_all = BibTeXValidator.validate_all

        def edit_then_validate(validator, **kwargs):
            """Simulate a report edit while validation is in flight."""
            report.write_bytes(b"external edit")
            return validate_all(validator, **kwargs)

        with patch.object(BibTeXValidator, "validate_all", edit_then_validate):
            code, _, stderr = self.run_cli("--offline", "--report", report)
        self.assertEqual(code, 1)
        self.assertIn("changed since", stderr)
        self.assertEqual(report.read_bytes(), b"external edit")
