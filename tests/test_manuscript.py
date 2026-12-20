"""Compile real citation artifacts before and after bibliography updates."""

import json
import os
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reference_validator.matching import Evidence
from reference_validator.validator import BibTeXValidator

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANUSCRIPT = r"""\documentclass{article}
\usepackage[backend=biber]{biblatex}
\addbibresource{refs.bib}
\begin{document}
Two references \cite{paper,site}.
\printbibliography
\end{document}
"""
BIBLIOGRAPHY = b"""% Keep the author comment and custom field.
@article{paper, title={{BERT}}, author={Lee, J.}, journal={AI}, year={2025}, mytag={local}}
@online{site, title={Guide}, year={2024}, url={https://example.org/}}
"""


class ManuscriptTests(unittest.TestCase):
    def run_checked(self, command, directory):
        completed = subprocess.run(
            command,
            cwd=directory,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
            timeout=120,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout[-6000:])

    def compile(self, directory):
        pdflatex = ["pdflatex", "-halt-on-error", "-interaction=nonstopmode", "paper.tex"]
        for command in (pdflatex, ["biber", "paper"], pdflatex, pdflatex):
            self.run_checked(command, directory)

        bibliography = (directory / "paper.bbl").read_text(encoding="utf-8")
        self.assertCountEqual(re.findall(r"\\entry\{([^{}]+)\}", bibliography), ["paper", "site"])
        log = (directory / "paper.log").read_text(encoding="utf-8", errors="replace")
        self.assertNotRegex(log, r"(?is)Citation\s+[^\n]+\s+undefined")
        self.assertNotRegex(log, r"(?i)There were undefined (references|citations)")

    def check_compiled_citations(self, directory):
        # Use the actual artifacts produced by biblatex and Biber, including
        # their native section and namespace conventions.
        (directory / "partial.bib").write_bytes(BIBLIOGRAPHY.split(b"@online")[0])
        for extension in ("aux", "bcf"):
            for bibliography, undefined in (("refs.bib", []), ("partial.bib", ["site"])):
                with self.subTest(artifact=extension, bibliography=bibliography):
                    result = subprocess.run(
                        [
                            sys.executable,
                            str(PROJECT_ROOT / "validate_bibtex.py"),
                            bibliography,
                            "--offline",
                            "--json",
                            "--citations",
                            "paper." + extension,
                            "--workers",
                            "1",
                        ],
                        cwd=directory,
                        capture_output=True,
                        text=True,
                        timeout=120,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    citations = json.loads(result.stdout)["citations"]
                    self.assertEqual(citations["keys"], ["paper", "site"])
                    self.assertEqual(citations["undefined"], undefined)
                    self.assertFalse(citations["error"])

    def setUp(self):
        """Require the actual toolchain in CI for all manuscript checks."""
        missing = [tool for tool in ("pdflatex", "biber") if not shutil.which(tool)]
        if missing:
            message = "TeX integration requires " + ", ".join(missing)
            if os.environ.get("REFERENCE_VALIDATOR_REQUIRE_TEX") == "1":
                self.fail(message)
            self.skipTest(message)

    def test_confirmed_journal_compiles_after_automatic_update(self):
        """Biber must pass a printable journal to LaTeX without altering local text."""
        data = {
            "doi": "10.1234/paper",
            "title": "BERT",
            "author": "Lee, J.",
            "year": "2025",
            "journal": "Energy & Buildings",
        }
        evidence = {"crossref": Evidence("found", data, method="doi", identifier=data["doi"])}
        with TemporaryDirectory() as workdir:
            directory = Path(workdir)
            (directory / "paper.tex").write_text(MANUSCRIPT, encoding="utf-8")
            source = directory / "refs.bib"
            original = BIBLIOGRAPHY.replace(b"journal={AI}", b"doi={10.1234/paper}")
            source.write_bytes(original)
            for attempt in range(2):
                validator = BibTeXValidator(str(source), update_bib=True)
                with patch.object(validator, "lookup", side_effect=[evidence, {}]):
                    paper, _ = validator.validate_all(show_progress=False, max_workers=1)
                self.assertEqual(paper.decision.status, "confirmed")
                if attempt:
                    self.assertFalse(paper.decision.proposals)
                validator.save_updated_bib()
                if not attempt:
                    self.compile(directory)
                self.assertEqual(
                    source.read_bytes(),
                    original.replace(
                        b"mytag={local}", rb"mytag={local}, journal = {Energy \& Buildings}"
                    ),
                )

    def test_offline_update_preserves_compiled_citations(self):
        """The offline CLI preserves the bibliography through repeated updates."""
        with TemporaryDirectory() as workdir:
            baseline = Path(workdir) / "before"
            updated = Path(workdir) / "after"
            for directory in (baseline, updated):
                directory.mkdir()
                (directory / "paper.tex").write_text(MANUSCRIPT, encoding="utf-8")
                (directory / "refs.bib").write_bytes(BIBLIOGRAPHY)

            self.compile(baseline)
            self.check_compiled_citations(baseline)
            command = [
                sys.executable,
                str(PROJECT_ROOT / "validate_bibtex.py"),
                "refs.bib",
                "--offline",
                "--update",
                "--workers",
                "1",
            ]
            for _ in range(2):
                self.run_checked(command, updated)
                self.assertEqual((updated / "refs.bib").read_bytes(), BIBLIOGRAPHY)
            self.compile(updated)


if __name__ == "__main__":
    unittest.main()
