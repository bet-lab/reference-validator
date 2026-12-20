#!/usr/bin/env python3
"""Public BibTeX validator API and script entry point."""

from reference_validator.cli import main
from reference_validator.gui import create_gui_app
from reference_validator.validator import (
    BibEntry,
    BibTeXValidator,
    LintMessage,
    ValidationResult,
)

__all__ = [
    "BibEntry",
    "BibTeXValidator",
    "LintMessage",
    "ValidationResult",
    "create_gui_app",
    "main",
]


if __name__ == "__main__":
    raise SystemExit(main())
