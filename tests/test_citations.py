"""Exercise citation parsing with the records produced by TeX and Biber."""

import json
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from reference_validator.citations import check_citations


class CitationTests(unittest.TestCase):
    """Use disposable artifacts to verify citekey and error reporting."""

    def check_file(self, name, content, known=("paper",)):
        """Write one supplied artifact and check it before discarding the fixture."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / name
            path.write_text(content, encoding="utf-8")
            return check_citations(path, known)

    def test_aux_combines_classic_and_biblatex_records_in_file_order(self):
        """Read comma lists, deduplicate keys, and ignore wildcard citations."""
        check = self.check_file(
            "manuscript.aux",
            r"""\relax
\citation{paper, first, *}
\abx@aux@cite{0}{second}
\abx@aux@segm{0}{0}{second}
\abx@aux@cite{first}
\abx@aux@nociteall
\citation{third, paper} % citation of a second work
% \citation{commented-out}
""",
        )
        self.assertEqual(check.keys, ["paper", "first", "second", "third"])
        self.assertEqual(check.undefined, ["first", "second", "third"])
        self.assertTrue(check.wildcard)
        self.assertEqual(check.error, "")

    def test_bcf_reads_namespaces_wildcards_and_dynamic_sets(self):
        """Use XML-decoded keys and check members of sets defined by the manuscript."""
        check = self.check_file(
            "manuscript.bcf",
            """<?xml version="1.0" encoding="UTF-8"?>
<bcf:controlfile xmlns:bcf="https://sourceforge.net/projects/biblatex">
  <bcf:section number="0">
    <bcf:citekey order="1" intorder="1">paper</bcf:citekey>
    <bcf:citekey order="2" intorder="1">* </bcf:citekey>
    <bcf:citekey type="set" members="paper, chapter">setname</bcf:citekey>
    <bcf:citekey order="3" intorder="1">setname</bcf:citekey>
  </bcf:section>
  <bcf:section number="1">
    <bcf:citekey order="1" intorder="1">chapter, A&amp;B</bcf:citekey>
  </bcf:section>
</bcf:controlfile>""",
        )
        self.assertEqual(check.keys, ["paper", "chapter", "A&B"])
        self.assertEqual(check.undefined, ["chapter", "A&B"])
        self.assertTrue(check.wildcard)
        self.assertEqual(check.error, "")

    def test_malformed_artifacts_produce_an_error(self):
        """Report failed parsing without drawing conclusions from partial records."""
        for name, data, expected in (
            ("broken.aux", "\\citation{paper}\n\\citation{unfinished", "line 2"),
            ("broken.bcf", "<controlfile><section>", "no element found"),
            ("unrelated.bcf", "<document/>", "controlfile"),
            ("doctype.bcf", "<!DOCTYPE controlfile><controlfile/>", "DOCTYPE"),
        ):
            with self.subTest(name=name):
                check = self.check_file(name, data)
                self.assertIn(expected, check.error)
                self.assertEqual(check.keys, [])
                self.assertEqual(check.undefined, [])


class CitationCliTests(unittest.TestCase):
    """Run manuscript checks through the offline command with real input files."""

    def setUp(self):
        """Give every check an isolated, complete bibliography with two aliases."""
        workspace = TemporaryDirectory()
        self.addCleanup(workspace.cleanup)
        self.directory = Path(workspace.name)
        self.source = self.directory / "refs.bib"
        self.bib = (
            b"@article{paper, title={A Paper}, author={Lee, Jane}, journal={AI}, "
            b"year={2025}, volume={4}, pages={1--9}, ids={legacy, alternate}}\n"
        )
        self.source.write_bytes(self.bib)

    def run_check(self, artifact, *options):
        """Return the process result from the public module entry point."""
        return subprocess.run(
            [
                sys.executable,
                "-m",
                "validate_bibtex",
                str(self.source),
                "--offline",
                "--strict",
                "--json",
                "--citations",
                str(artifact),
                *map(str, options),
            ],
            capture_output=True,
            text=True,
        )

    def test_biber_and_biblatex_accept_aliases_and_keep_cited_keys(self):
        """Resolve both IDs without replacing them with the owning entry key."""
        inputs = {
            "paper.bcf": (
                '<bcf:controlfile xmlns:bcf="https://sourceforge.net/projects/biblatex">'
                "<bcf:section><bcf:citekey>paper</bcf:citekey>"
                "<bcf:citekey>legacy</bcf:citekey>"
                "<bcf:citekey>alternate</bcf:citekey>"
                "</bcf:section></bcf:controlfile>"
            ),
            "paper.aux": "\\abx@aux@cite{0}{paper}\n\\abx@aux@cite{0}{legacy}\n"
            "\\abx@aux@cite{0}{alternate}\n",
        }
        for name, data in inputs.items():
            with self.subTest(artifact=name):
                path = self.directory / name
                path.write_text(data, encoding="utf-8")
                result = self.run_check(path)
                report = json.loads(result.stdout)
                self.assertEqual(report["citations"]["keys"], ["paper", "legacy", "alternate"])
                self.assertEqual(report["citations"]["undefined"], [])
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_classic_aux_and_undefined_biber_keys_still_report_findings(self):
        """Apply alias resolution only to biblatex and Biber citations."""
        for name, data, keys, undefined in (
            (
                "paper.aux",
                "\\abx@aux@cite{0}{legacy}\n\\citation{legacy,missing}\n",
                ["legacy", "missing"],
                ["legacy", "missing"],
            ),
            (
                "paper.bcf",
                "<controlfile><section><citekey>legacy</citekey><citekey>missing</citekey>"
                "</section></controlfile>",
                ["legacy", "missing"],
                ["missing"],
            ),
        ):
            with self.subTest(artifact=name):
                path = self.directory / name
                path.write_text(data, encoding="utf-8")
                result = self.run_check(path)
                report = json.loads(result.stdout)
                self.assertEqual(report["citations"]["keys"], keys)
                self.assertEqual(report["citations"]["undefined"], undefined)
                self.assertEqual(result.returncode, 3, result.stderr)
                self.assertFalse(report["incomplete"])

    def test_unknown_bcf_encoding_blocks_update_and_preserves_json(self):
        """Report an incomplete check and leave both bibliography files untouched."""
        path = self.directory / "paper.bcf"
        path.write_bytes(b'<?xml version="1.0" encoding="no-such-encoding"?><controlfile/>')
        output = self.directory / "existing.bib"
        output.write_bytes(b"Existing content\n")
        result = self.run_check(path, "--update", "--output", output)
        self.assertEqual(result.returncode, 4, result.stderr)
        report = json.loads(result.stdout)
        self.assertTrue(report["incomplete"])
        self.assertIn("no-such-encoding", report["citations"]["error"])
        self.assertEqual(report["citations"]["keys"], [])
        self.assertEqual(report["citations"]["undefined"], [])
        self.assertNotIn("Traceback", result.stderr)
        self.assertEqual(self.source.read_bytes(), self.bib)
        self.assertEqual(output.read_bytes(), b"Existing content\n")
