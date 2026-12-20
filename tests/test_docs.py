"""Keep the published command-line reference in step with the argument parser."""

import argparse
import re
import unittest
from pathlib import Path

from reference_validator.cli import _parser

_USAGE = Path(__file__).resolve().parents[1] / "docs" / "source" / "usage.md"
_OPTION_CELL = re.compile(r"`[^`]+`(?:, `[^`]+`)*")
_DEFAULT = re.compile(r"\bDefault (\S+?)\.(?:\s|$)")
_DEFAULT_WORD = re.compile(r"\bdefault", re.IGNORECASE)


def _documented_options():
    """Map each row of the usage guide's option table to its declarations and behavior text.

    A row is keyed by the set of names in its first cell, so ``-o PATH`` and
    ``--output PATH`` become ``{"-o", "--output"}``; its value is the tuple of
    backticked declarations and the behavior text. The table is every line from
    its header to the next blank line, as Markdown renders it, so a row without a
    leading pipe still counts. Raises ``ValueError`` when the section or table is
    missing, when an option cell holds anything but comma-separated backticked
    declarations, or when two rows name the same options.
    """
    text = _USAGE.read_text(encoding="utf-8")
    heading = "## Command-Line Options"
    if heading not in text:
        raise ValueError(f"{_USAGE} has no '{heading}' section")
    lines = text.split(heading, 1)[1].splitlines()
    start = next((n for n, line in enumerate(lines) if line.startswith("| Option |")), None)
    if start is None or not re.fullmatch(r"\|(\s*-+\s*\|)+", lines[start + 1].strip()):
        raise ValueError(f"{_USAGE} has no option table under '{heading}'")
    rows = {}
    for line in lines[start + 2 :]:
        if not line.strip():
            break
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 2 or not _OPTION_CELL.fullmatch(cells[0]) or not cells[1]:
            raise ValueError(f"Malformed option row: {line}")
        declarations = tuple(re.findall(r"`([^`]+)`", cells[0]))
        names = frozenset(declaration.split()[0] for declaration in declarations)
        if names in rows:
            raise ValueError(f"Duplicate option row: {line}")
        rows[names] = (declarations, cells[1])
    return rows


def _parser_options():
    """Map each parser argument's names to the argparse action that defines it."""
    return {
        frozenset(action.option_strings or [action.dest]): action for action in _parser()._actions
    }


class UsageGuideTests(unittest.TestCase):
    """Fail when an option is added, renamed, or retuned without updating the guide."""

    def test_option_table_lists_exactly_the_parser_arguments(self):
        """Every parser argument has one row, and every row names a real argument."""
        documented = set(_documented_options())
        defined = set(_parser_options())
        self.assertEqual(
            sorted(map(sorted, documented - defined)), [], "rows without a parser argument"
        )
        self.assertEqual(
            sorted(map(sorted, defined - documented)), [], "parser arguments without a row"
        )

    def test_option_cells_show_whether_each_argument_takes_a_value(self):
        """Each declaration is the argument's name, followed by a value name only if it takes one."""
        rows = _documented_options()
        for names, action in _parser_options().items():
            declarations = rows.get(names, ((), ""))[0]
            for declaration in declarations:
                with self.subTest(declaration=declaration):
                    parts = declaration.split(" ")
                    if not action.option_strings:
                        self.assertEqual(parts, [action.dest])
                    elif action.nargs == 0:
                        self.assertEqual(len(parts), 1)
                    else:
                        self.assertEqual(len(parts), 2)
                        if action.metavar:
                            self.assertEqual(parts[1], action.metavar)
                        else:
                            self.assertRegex(parts[1], r"\A[A-Z_]+\Z")

    def test_option_table_states_each_default_value(self):
        """A row states its argument's default once, in canonical form, zero included.

        A row whose argument has no meaningful default mentions no default at all.
        """
        rows = _documented_options()
        for names, action in _parser_options().items():
            default = action.default
            if default is None or default is False or default is argparse.SUPPRESS:
                expected = []
            else:
                expected = [str(default)]
            text = rows.get(names, ((), ""))[1]
            with self.subTest(option=sorted(names)):
                self.assertEqual(_DEFAULT.findall(text), expected)
                self.assertEqual(len(_DEFAULT_WORD.findall(text)), len(expected))


if __name__ == "__main__":
    unittest.main()
