import os
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from validate_bibtex import BibTeXValidator, ValidationResult, create_gui_app, main

BIBLIOGRAPHY = b"""@article{paper,
  title = {{BERT}},
  author = {Lee, J.},
  journal = {AI},
  year = {2025},
  mytag = {keep this}
}
@online{site, title={Guide}, year={2024}, url={https://example.org/}}
"""


def run_cli(source, *args):
    stdout = StringIO()
    stderr = StringIO()
    with patch("sys.argv", ["bibtex-validator", str(source), *args]):
        with redirect_stdout(stdout), redirect_stderr(stderr):
            try:
                status = main()
            except SystemExit as error:
                status = error.code
    return status, stdout.getvalue(), stderr.getvalue()


class ContainmentTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.source = self.directory / "bibtex_paper.bib"
        self.source.write_bytes(BIBLIOGRAPHY)

    def test_default_reports_both_records_without_writing(self):
        status, stdout, stderr = run_cli(self.source, "--offline", "--workers", "1")
        self.assertEqual(status, 0, stderr)
        self.assertIn("Total entries: 2", stdout)
        self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)

    def test_invalid_options_fail_before_validating(self):
        for args in (
            ("--update", "--workers", "0"),
            ("--delay", "-1"),
            ("--delay", "nan"),
            ("--gui", "--port", "65536"),
            ("--gui", "--update"),
        ):
            with self.subTest(args=args):
                with patch.object(BibTeXValidator, "validate_all") as validate, patch(
                    "uvicorn.run", side_effect=AssertionError("GUI startup")
                ), patch("webbrowser.open"):
                    status, _, stderr = run_cli(self.source, *args)
                self.assertNotEqual(status, 0)
                self.assertTrue(stderr)
                validate.assert_not_called()
                self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)

    def test_report_prefix_is_resolved_before_collision_checks(self):
        with patch.object(BibTeXValidator, "validate_all") as validate:
            status, _, stderr = run_cli(self.source, "--report", str(self.directory / "paper.bib"))
        self.assertNotEqual(status, 0)
        self.assertIn("report", stderr.lower())
        validate.assert_not_called()
        self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)

    def test_report_aliases_are_rejected(self):
        for alias_type, link in (("symlink", os.symlink), ("hardlink", os.link)):
            with self.subTest(alias_type=alias_type):
                alias = self.directory / f"bibtex_{alias_type}.bib"
                link(self.source, alias)
                with patch.object(BibTeXValidator, "validate_all") as validate:
                    status, _, stderr = run_cli(self.source, "--report", str(alias))
                self.assertNotEqual(status, 0)
                self.assertIn("report", stderr.lower())
                validate.assert_not_called()
                self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)

    def test_report_cannot_overwrite_output(self):
        output = self.directory / "bibtex_updated.bib"
        output.write_bytes(b"existing destination")
        with patch.object(BibTeXValidator, "validate_all") as validate:
            status, _, stderr = run_cli(
                self.source, "--update", "--output", str(output), "--report", str(output)
            )
        self.assertNotEqual(status, 0)
        self.assertIn("report", stderr.lower())
        validate.assert_not_called()
        self.assertEqual(output.read_bytes(), b"existing destination")
        self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)

    def test_output_aliases_are_rejected(self):
        for alias_type, link in (("symlink", os.symlink), ("hardlink", os.link)):
            with self.subTest(alias_type=alias_type):
                alias = self.directory / f"output_{alias_type}.bib"
                link(self.source, alias)
                with patch.object(BibTeXValidator, "validate_all") as validate:
                    status, _, stderr = run_cli(self.source, "--update", "--output", str(alias))
                self.assertNotEqual(status, 0)
                self.assertRegex(stderr.lower(), r"output|unsafe input path.*link")
                validate.assert_not_called()
                self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)
                self.assertEqual(alias.read_bytes(), BIBLIOGRAPHY)

    def test_failed_worker_is_counted_in_input_order(self):
        def validate_entry(_validator, entry, **kwargs):
            if entry["ID"] == "paper":
                raise RuntimeError("test worker exception")
            return ValidationResult(entry_key=entry["ID"])

        with patch.object(BibTeXValidator, "validate_entry", validate_entry):
            _, stdout, _ = run_cli(self.source, "--workers", "2")
        self.assertIn("Total entries: 2", stdout)
        self.assertLess(stdout.index("[paper]"), stdout.index("[site]"))
        self.assertIn("test worker exception", stdout[stdout.index("[paper]") :])
        self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)

    def test_duplicate_keys_do_not_collapse_or_reorder_records(self):
        duplicate = b"@misc{paper, title={Different work}}\n"
        self.source.write_bytes(BIBLIOGRAPHY + duplicate)
        _, stdout, _ = run_cli(self.source, "--offline", "--workers", "2")
        self.assertIn("Total entries: 3", stdout)
        self.assertEqual(stdout.count("[paper]"), 2)
        self.assertLess(stdout.index("[paper]"), stdout.index("[site]"))
        self.assertLess(stdout.index("[site]"), stdout.rindex("[paper]"))
        self.assertIn("duplicate citekey", stdout.lower())
        self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY + duplicate)

    def test_gui_write_routes_leave_unverified_conflict_untouched(self):
        for path, data in (
            ("/api/accept_all_global", {}),
            ("/api/save", {"entry_key": "paper", "accepted_fields": ["year"]}),
            ("/api/restore", {"entry_key": "paper", "field": "year"}),
        ):
            with self.subTest(path=path):
                validator = BibTeXValidator(str(self.source), offline=True)
                result = ValidationResult(
                    entry_key="paper",
                    fields_conflict={"year": ("2025", "1980")},
                    original_values={"year": "2025"},
                )
                app = create_gui_app(validator, [result])
                with TestClient(app, base_url="http://127.0.0.1") as client:
                    response = client.get("/api/entries")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(response.json()["entries"][0]["key"], "paper")
                    with patch.object(BibTeXValidator, "validate_entry") as validate:
                        client.post(path, json=data)
                    validate.assert_not_called()
                self.assertEqual(self.source.read_bytes(), BIBLIOGRAPHY)


if __name__ == "__main__":
    unittest.main()
