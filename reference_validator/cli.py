"""Command-line validation, optional application, and report delivery."""

import argparse
import math
import sys
from contextlib import nullcontext, redirect_stdout
from pathlib import Path
from typing import Optional, Sequence

from .citations import check_citations, review_citations
from .reports import effective_report_path, render_report, report_data
from .source import check_paths, prepare_report
from .validator import BibTeXValidator

__all__ = ["main"]

_ERROR = 1
_USAGE = 2
_FINDINGS = 3
_INCOMPLETE = 4


def _parser() -> argparse.ArgumentParser:
    """Define the legacy CLI and the opt-in manuscript checks."""
    parser = argparse.ArgumentParser(description="Validate and enrich BibTeX entries.")
    parser.add_argument("bib_file", type=Path, help="Input BibTeX file")
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        help="Destination bibliography (requires --update or --gui)",
    )
    parser.add_argument(
        "-r",
        "--report",
        type=Path,
        help="Write the report to a file with a bibtex_ prefix (default: stdout)",
    )
    parser.add_argument("-u", "--update", action="store_true", help="Apply eligible updates")
    parser.add_argument(
        "-d",
        "--delay",
        type=float,
        default=1.0,
        help="Minimum seconds between requests to the same provider (default: 1.0)",
    )
    parser.add_argument("--no-progress", action="store_true", help="Hide progress indicators")
    parser.add_argument("--gui", action="store_true", help="Launch the browser review interface")
    parser.add_argument(
        "--workers",
        type=int,
        default=30,
        help="Number of threads for parallel validation (default: 30)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8010,
        help="GUI server port (default: 8010)",
    )
    parser.add_argument("--offline", action="store_true", help="Skip all provider requests")
    parser.add_argument("--json", action="store_true", help="Output a versioned JSON report")
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Exit 3 for findings or 4 for an incomplete check",
    )
    parser.add_argument(
        "--citations",
        type=Path,
        metavar="AUX_OR_BCF",
        help="Check citekeys in a compiled .aux or .bcf file",
    )
    return parser


def _check_options(args: argparse.Namespace) -> None:
    """Reject invalid values and mutually incompatible workflows before validation."""
    if args.workers <= 0:
        raise ValueError("--workers must be greater than zero")
    if not math.isfinite(args.delay) or args.delay < 0:
        raise ValueError("--delay must be finite and nonnegative")
    if not 1 <= args.port <= 65535:
        raise ValueError("--port must be between 1 and 65535")
    if args.gui and args.update:
        raise ValueError("--gui cannot be combined with --update")
    if args.gui and (args.json or args.report or args.strict):
        raise ValueError("--gui cannot be combined with --json, --report or --strict")
    if args.output is not None and not (args.update or args.gui):
        raise ValueError("--output requires --update or --gui")
    if args.citations and args.citations.suffix.lower() not in (".aux", ".bcf"):
        raise ValueError("--citations requires an .aux or .bcf file")


def _check_destinations(
    source: Path, output: Optional[Path], report: Optional[Path], citations: Optional[Path]
) -> None:
    """Validate effective destinations and protect both supplied input files."""
    check_paths(source, output, report, citations=citations)
    for label, destination in (("output bibliography", output), ("report", report)):
        if destination is not None and not destination.parent.is_dir():
            raise ValueError(f"The {label} parent directory does not exist: {destination.parent}")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Run validation and return the documented exit status.

    The report goes to stdout or the report file, so JSON stdout stays report-only.
    Progress and diagnostics go to stderr, including a refused update and a
    citation file that cannot be read or parsed. With ``--gui`` the browser review shows
    citation errors instead, and the status is the server's.
    """
    parser = _parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as error:
        return error.code if isinstance(error.code, int) else _USAGE

    source = args.bib_file
    output = args.output
    if (args.update or (args.gui and args.citations is not None)) and output is None:
        output = source
    try:
        _check_options(args)
        report = effective_report_path(args.report) if args.report is not None else None
        _check_destinations(source, output, report, args.citations)
        write_report = prepare_report(report) if report is not None else None
    except (OSError, RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return _USAGE

    update_error = None
    try:
        with redirect_stdout(sys.stderr) if args.json else nullcontext():
            validator = BibTeXValidator(
                bib_file=str(source),
                output_file=str(output) if output is not None else None,
                update_bib=args.update,
                delay=args.delay,
                offline=args.offline,
                citation_file=args.citations,
            )
            if args.gui:
                from .live import run_live_gui

                return run_live_gui(
                    validator,
                    args.port,
                    show_progress=not args.no_progress,
                    max_workers=args.workers,
                    citations=(
                        review_citations(args.citations, validator.db.entries)
                        if args.citations is not None
                        else None
                    ),
                )
            validator.validate_all(show_progress=not args.no_progress, max_workers=args.workers)
            citations = None
            if args.citations is not None:
                bibliography_keys = (entry["ID"] for entry in validator.db.entries)
                ids_fields = (entry["ids"] for entry in validator.db.entries if "ids" in entry)
                citations = check_citations(
                    args.citations, bibliography_keys, ids_fields=ids_fields
                )
            data = report_data(validator, citations)
            if args.update:
                if data["incomplete"]:
                    update_error = "Bibliography update refused because validation is incomplete."
                else:
                    try:
                        _check_destinations(source, output, report, args.citations)
                        validator.save_updated_bib()
                    except (OSError, RuntimeError, ValueError) as error:
                        update_error = str(error)
                    data = report_data(validator, citations)
        # Explain known failures before report delivery, which can fail on its own.
        if update_error is not None:
            print(f"Error: {update_error}", file=sys.stderr)
        if citations is not None and citations.error:
            print(f"Error: Citation check incomplete: {citations.error}", file=sys.stderr)
        report_text = render_report(data, json_format=args.json)
        if write_report is None:
            sys.stdout.write(report_text)
        else:
            _check_destinations(source, output, report, args.citations)
            write_report(report_text)
    except (ImportError, OSError, RuntimeError, ValueError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return _ERROR

    if args.strict and data["incomplete"]:
        return _INCOMPLETE
    if update_error is not None or (citations and citations.error):
        return _ERROR
    if args.strict and data["has_findings"]:
        return _FINDINGS
    return 0
