import os
import random
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reference_validator.source import (
    Bibliography,
    SourceError,
    atomic_report,
    check_paths,
    prepare_report,
)

ROOT = Path(__file__).resolve().parents[1]
TWO_CITATIONS = (
    b"@article{paper, title={{BERT} in practice}, year=2025}\n"
    b"@online{site, title={Guide}, url={https://example.org/}, mytag={local}}\n"
)


class SourceTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.source = self.folder / "original.bib"
        self.output = self.folder / "saved.bib"
        self.source.write_bytes(TWO_CITATIONS)

    def test_examples_preserved_on_save_and_reload(self):
        for filename, count in (("references_test.bib", 13), ("comprehensive_test.bib", 100)):
            with self.subTest(filename=filename):
                data = (ROOT / filename).read_bytes()
                self.source.write_bytes(data)
                bib = Bibliography(self.source, self.output)
                self.assertEqual(bib.issues, [])
                self.assertEqual(len(bib.db.entries), count)
                bib.apply({})
                self.assertEqual(self.output.read_bytes(), data)
                second = Bibliography(self.output, self.output)
                with patch("os.replace") as replace:
                    second.apply({})
                replace.assert_not_called()
                self.assertEqual(self.output.read_bytes(), data)
                self.assertEqual(self.source.read_bytes(), data)

    def test_updates_are_relative_to_original_bytes(self):
        bib = Bibliography(self.source, self.source)
        self.assertEqual(bib.positions, [1, 2])
        self.assertEqual([entry["ID"] for entry in bib.db.entries], ["paper", "site"])
        self.assertEqual(bib.db.entries[1]["ENTRYTYPE"], "online")
        changes = {"paper": {"year": "2026", "doi": "10.1234/example"}}
        self.assertIs(bib.apply(changes), bib.db)
        self.assertEqual(
            self.source.read_bytes(),
            TWO_CITATIONS.replace(b"2025", b"2026, doi = {10.1234/example}"),
        )
        with patch("os.replace") as replace:
            bib.apply(changes)
        replace.assert_not_called()
        bib.apply({"paper": {"year": "2026"}})
        self.assertEqual(self.source.read_bytes(), TWO_CITATIONS.replace(b"2025", b"2026"))
        bib.apply({})
        self.assertEqual(self.source.read_bytes(), TWO_CITATIONS)
        self.assertEqual(bib.db.entries[0]["year"], "2025")

    def test_no_entries_cannot_replace_a_nonempty_destination(self):
        self.output.write_bytes(TWO_CITATIONS)
        for data in (b"", b"% notes\n", b"@comment{No entries}\n"):
            with self.subTest(data=data):
                self.source.write_bytes(data)
                bib = Bibliography(self.source, self.output)
                self.assertEqual(bib.issues, [])
                with self.assertRaisesRegex(SourceError, "no entries"):
                    bib.apply({})
                self.assertEqual(self.output.read_bytes(), TWO_CITATIONS)
                self.assertEqual(Bibliography(self.source, self.source).apply({}).entries, [])
                self.assertEqual(self.source.read_bytes(), data)

    def test_entry_examples_in_comments_and_values_are_not_declarations(self):
        data = (
            b"Article (draft, under review)\nExample (x, y = 2)\n"
            b"% article{ignored,title={Example}}\n"
            b"@comment{\nbook{ignored,title={Example}}\n}\n"
            b'@string{prefix = "Text" # {\narticle{ignored,title={Example}}\n}}\n'
            b'@preamble{"\nonline{ignored,title={Example}}\n"}\n'
            b"@misc{actual, title=prefix, note={\narticle{ignored,title={Example}}\n}}\n"
        )
        self.source.write_bytes(data)
        bib = Bibliography(self.source, self.output)
        self.assertEqual(bib.issues, [])
        self.assertEqual([entry["ID"] for entry in bib.apply({}).entries], ["actual"])
        self.assertEqual(self.output.read_bytes(), data)

    def test_braces_macros_comments_and_mixed_line_endings(self):
        data = (
            "\ufeff% Unchanged – user@example.org\r\n"
            "@comment{\n@article{hidden, title={ignore}}\n}\r\n"
            '@string{prefix="Part "}\r\n@preamble{"Text"}\r\n'
            '@Custom(key,\r\n\tTitle = prefix # "A",\r\n\tmonth = jan,\r\n'
            '\tNote = "élève {a, b} (x)",\r\n\tMY-field = {{\\LaTeX} {©}},\r\n)\r\n'
        ).encode()
        self.source.write_bytes(data)
        bib = Bibliography(self.source, self.output)
        self.assertFalse(bib.issues)
        self.assertEqual(len(bib.db.entries), 1)
        self.assertEqual(bib.db.entries[0]["title"], "Part A")
        self.assertEqual(bib.db.entries[0]["month"], "January")
        bib.apply({"key": {"title": "Part A", "note": "바뀜", "year": "2024"}})
        expected = data.replace("élève {a, b} (x)".encode(), "바뀜".encode())
        expected = expected.replace(b"\r\n)", b"\r\n\tyear = {2024},\r\n)")
        self.assertEqual(self.output.read_bytes(), expected)
        self.assertEqual(self.source.read_bytes(), data)
        for field in ("title", "month"):
            with self.assertRaises(SourceError):
                bib.apply({"key": {field: "replace macro"}})
            self.assertEqual(self.output.read_bytes(), expected)

    def test_only_target_value_changes_across_generated_layouts(self):
        rng = random.Random(14)
        for _ in range(24):
            nl = rng.choice(["\r\n", "\n"])
            ws = rng.choice(["", " ", "\t", nl + "  "])
            left, right = rng.choice([("(", ")"), ("{", "}")])
            opening, closing = rng.choice([('"', '"'), ("{", "}")])
            prefix = (
                f"% title = {{before}}{nl}@article{{other,title={{before}}}}{nl}"
                f"@online{left}site,{ws}TiTle{ws}={ws}{opening}"
            )
            suffix = (
                f"{closing},{ws}note={{before, {{protected}} @online{{inner}}}}"
                f"{rng.choice(['', ','])}{ws}{right}{nl}% before"
            )
            self.source.write_bytes((prefix + "before" + suffix).encode())
            bib = Bibliography(self.source, self.output)
            bib.apply({"site": {"title": "after {BERT}"}})
            self.assertEqual(self.output.read_bytes(), (prefix + "after {BERT}" + suffix).encode())

    def test_source_issues_have_positions_and_block_all_edits(self):
        for bad, message in (
            ("@misc{paper, title={second}}", "duplicate"),
            ("@misc{bad, Title={first}, title={second}}", "duplicate"),
            ("@misc{bad, title={broken}", "unparsed"),
            ("@misc{bad, title=undefined}", "unparsed"),
            ("@misc{bad, field=}", "unparsed"),
            ("@misc{bad, title={extra}}}", "unparsed"),
            ("@missing_delimiter", "unparsed"),
            ("@misc{, title={no key}}", "unparsed"),
            ("@string{bad, title={wrong declaration}}", "unparsed"),
            ("@preamble{bad, title={wrong declaration}}", "unparsed"),
            ("text@misc{bad, title={ambiguous}}", "unparsed"),
            ("text% @misc{bad, title={ambiguous}}", "unparsed"),
            ("% @article{lost, title={Ambiguous comment}}", "ambiguous comment"),
            ("article{lost, title={Missing marker}}", "missing @"),
            ("  ONLINE (lost, title={Missing marker})", "missing @"),
        ):
            with self.subTest(bad=bad):
                data = TWO_CITATIONS + bad.encode() + b"\n@book{last, title={OK}}\n"
                self.source.write_bytes(data)
                bib = Bibliography(self.source, self.output)
                self.assertIn("line 3", bib.issues[0].lower())
                self.assertIn(message, bib.issues[0].lower())
                self.assertEqual(len(bib.positions), len(bib.db.entries))
                self.assertEqual(bib.db.entries[-1]["ID"], "last")
                self.assertEqual(bib.positions[-1], 4)
                with self.assertRaises(SourceError):
                    bib.apply({"site": {"year": "2024"}})
                self.assertFalse(self.output.exists())
                self.assertEqual(self.source.read_bytes(), data)

    def test_parenthesized_directives_do_not_expose_inner_declarations(self):
        data = (
            b"@comment(Reference (2026)\n@article{paper, title={ignored}}\n)\n"
            b'@string(pub="Series (A)")\n' + TWO_CITATIONS
        )
        self.source.write_bytes(data)
        bib = Bibliography(self.source, self.output)
        self.assertEqual(bib.issues, [])
        self.assertEqual(bib.positions, [5, 6])
        self.assertEqual(bib.db.strings["pub"], "Series (A)")
        bib.apply({"paper": {"year": "2024"}})
        self.assertEqual(self.output.read_bytes(), data.replace(b"2025", b"2024"))

    def test_percent_declarations_with_split_headers_block_writes(self):
        for prefix in (b"% @article\n{", b"notes % @article \r\n  (", b"% @article\n\n\t{"):
            with self.subTest(prefix=prefix):
                close = b")" if prefix.endswith(b"(") else b"}"
                data = prefix + b"hidden, title={H}" + close + b"\n" + TWO_CITATIONS
                self.source.write_bytes(data)
                self.output.write_bytes(b"existing")
                bib = Bibliography(self.source, self.output)
                self.assertIn("line 1", bib.issues[0])
                with self.assertRaisesRegex(SourceError, "ambiguous comment"):
                    bib.apply({})
                self.assertEqual(self.output.read_bytes(), b"existing")
                self.assertEqual(self.source.read_bytes(), data)

    def test_percent_comments_do_not_capture_the_next_declaration(self):
        data = b"% Contact user@example.org\n% See @article below\r\n  " + TWO_CITATIONS
        self.source.write_bytes(data)
        bib = Bibliography(self.source, self.output)
        self.assertEqual(bib.issues, [])
        self.assertEqual(bib.positions, [3, 4])
        bib.apply({})
        self.assertEqual(self.output.read_bytes(), data)

    def test_bad_edits_leave_db_and_disk_untouched(self):
        bib = Bibliography(self.source, self.source)
        initial = bib.db
        for changes in (
            {"paper": {"ID": "new"}},
            {"paper": {"entrytype": "article"}},
            {"paper": {"title,doi": "bad"}},
            {"paper": {"title": "ok}, year={1980"}},
            {"paper": {"title": "ok}\n@misc{other,title={more}"}},
            {"paper": {"year": "2024", "note": "{"}},
            {"paper": {"title": "{}"}},  # parser normalizes this to an empty value
            {"missing": {"title": "new"}},
        ):
            with self.subTest(changes=changes), self.assertRaises(SourceError):
                bib.apply(changes)
            self.assertIs(bib.db, initial)
            self.assertEqual(self.source.read_bytes(), TWO_CITATIONS)

    def test_stale_input_and_output_including_absence(self):
        for changed in (self.source, self.output):
            self.source.write_bytes(TWO_CITATIONS)
            bib = Bibliography(self.source, self.output)
            changed.write_bytes(b"external change")
            with self.assertRaises(SourceError):
                bib.apply({"paper": {"year": "2024"}})
            self.assertEqual(changed.read_bytes(), b"external change")
        bib = Bibliography(self.source, self.output)
        bib.apply({})
        self.output.write_bytes(b"later change")
        with self.assertRaises(SourceError):
            bib.apply({})
        self.assertEqual(self.output.read_bytes(), b"later change")

    def test_change_during_staging_blocks_commit(self):
        bib = Bibliography(self.source, self.source)
        initial = bib.db
        with patch("os.fsync", side_effect=lambda _: self.source.write_bytes(b"external")):
            with self.assertRaises(SourceError):
                bib.apply({"site": {"year": "2024"}})
        self.assertEqual(self.source.read_bytes(), b"external")
        self.assertIs(bib.db, initial)
        self.assertEqual(list(self.folder.iterdir()), [self.source])

    def test_interrupted_writes_keep_state_and_allow_retry(self):
        self.output.write_bytes(b"existing")
        self.output.chmod(0o640)
        bib = Bibliography(self.source, self.output)
        initial = bib.db
        for operation in ("os.fsync", "os.replace"):
            with patch(operation, side_effect=OSError("interrupted")):
                with self.assertRaises(OSError):
                    bib.apply({"paper": {"year": "2024"}})
                with self.assertRaises(OSError):
                    atomic_report(self.output, "report")
            self.assertIs(bib.db, initial)
            self.assertEqual(self.output.read_bytes(), b"existing")
            self.assertEqual(set(self.folder.iterdir()), {self.source, self.output})
        bib.apply({"paper": {"year": "2024"}})
        self.assertEqual(self.output.read_bytes(), TWO_CITATIONS.replace(b"2025", b"2024"))
        self.assertEqual(self.output.stat().st_mode & 0o777, 0o640)
        atomic_report(self.output, "검사\n")
        self.assertEqual(self.output.read_bytes(), "검사\n".encode())

    def test_aliases_and_collisions_are_read_only(self):
        for target in (self.source, self.output):
            with self.assertRaises(SourceError):
                check_paths(self.source, self.output, target)
        alias = self.folder / "alias"
        alias.symlink_to(self.folder, target_is_directory=True)
        with self.assertRaises(SourceError):
            check_paths(self.source, alias / self.source.name)
        with self.assertRaises(SourceError):
            check_paths(self.source, self.output, alias / self.output.name)
        self.output.symlink_to(self.source)
        self.assertEqual(len(Bibliography(self.output, self.output).db.entries), 2)
        check_paths(self.output, None, self.folder / "report")
        with self.assertRaises(SourceError):
            Bibliography(self.output, self.output).apply({})
        with self.assertRaises(SourceError):
            atomic_report(self.output, "report")
        with self.assertRaises(SourceError):
            check_paths(self.source, self.output)
        os.link(self.source, self.folder / "hardlink")
        with self.assertRaises(SourceError):
            check_paths(self.source, self.source)
        self.assertEqual(self.source.read_bytes(), TWO_CITATIONS)

    def test_report_must_still_match_at_save_time(self):
        for state in (b"appeared", b"edited"):
            write = prepare_report(self.output)
            self.output.write_bytes(state)
            with self.assertRaises(SourceError):
                write("new report")
            self.assertEqual(self.output.read_bytes(), state)
        write = prepare_report(self.output)
        self.output.rename(self.folder / "moved")
        self.output.write_bytes(b"edited")
        with self.assertRaises(SourceError):
            write("new report")
        self.assertEqual(self.output.read_bytes(), b"edited")
        self.assertEqual(
            set(self.folder.iterdir()), {self.source, self.output, self.folder / "moved"}
        )

    def test_parent_directory_change_rejects_missing_destinations(self):
        parent = self.folder / "reports"
        parent.mkdir()
        report = parent / "report.txt"
        output = parent / "output.bib"
        write = prepare_report(report)
        bib = Bibliography(self.source, output)
        parent.rename(self.folder / "old")
        parent.mkdir()
        with self.assertRaises(SourceError):
            write("new report")
        with self.assertRaises(SourceError):
            bib.apply({})
        self.assertEqual(list(parent.iterdir()), [])
        self.assertEqual(self.source.read_bytes(), TWO_CITATIONS)


if __name__ == "__main__":
    unittest.main()
