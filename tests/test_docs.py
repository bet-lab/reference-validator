"""Keep the published command-line reference in step with the argument parser."""

import argparse
import re
import unittest
from pathlib import Path

from reference_validator.cli import _parser

_USAGE = Path(__file__).resolve().parents[1] / "docs" / "source" / "usage.md"


def _documented_options():
    """Map each row of the usage guide's option table to its behavior text.

    A row is keyed by the set of names in its first cell, so ``-o PATH`` and
    ``--output PATH`` become ``{"-o", "--output"}``. Raises ``ValueError`` if the
    section is missing, so a renamed heading cannot turn the check into a no-op.
    """
    text = _USAGE.read_text(encoding="utf-8")
    heading = "## Command-Line Options"
    if heading not in text:
        raise ValueError(f"{_USAGE} has no '{heading}' section")
    section = text.split(heading, 1)[1].split("\n## ", 1)[0]
    rows = {}
    for line in section.splitlines():
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if len(cells) != 2 or not cells[0].startswith("`"):
            continue
        names = frozenset(name.split()[0] for name in re.findall(r"`([^`]+)`", cells[0]))
        rows[names] = cells[1]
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

    def test_option_table_states_each_nontrivial_default(self):
        """A row for an argument with a default value states that value."""
        rows = _documented_options()
        for names, action in _parser_options().items():
            default = action.default
            if default in (None, False, argparse.SUPPRESS):
                continue
            with self.subTest(option=sorted(names)):
                self.assertIn(f"Default {default}.", rows.get(names, ""))


if __name__ == "__main__":
    unittest.main()
