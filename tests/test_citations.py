"""Exercise citation parsing with the records produced by TeX and Biber."""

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
