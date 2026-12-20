"""Keep the original UTF-8 source authoritative while reviewing BibTeX edits."""

import os
import re
import stat
from bisect import bisect_right
from dataclasses import dataclass
from difflib import unified_diff
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable, Dict, List, NamedTuple, Optional, Tuple

from bibtexparser.bibdatabase import STANDARD_TYPES, BibDatabase, UndefinedString
from bibtexparser.bparser import BibTexParser


class SourceError(ValueError):
    """An ambiguous or stale edit requires a fresh review."""


def _check_target(path: Path, label: str):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise SourceError(f"Unsafe {label} path (link or non-regular file): {path}")


def _same_file(a: Path, b: Path) -> bool:
    if a.resolve() == b.resolve():
        return True
    try:
        return a.samefile(b)
    except FileNotFoundError:
        return False


def check_paths(
    source: Path,
    output: Optional[Path] = None,
    report: Optional[Path] = None,
    *,
    citations: Optional[Path] = None,
):
    """Reject unsafe writes and collisions with either supplied input file."""
    if report is not None:
        _check_target(report, "report")
        if _same_file(source, report) or (output is not None and _same_file(output, report)):
            raise SourceError("The report must be separate from the input and output.")
        if citations is not None and _same_file(citations, report):
            raise SourceError(f"The report cannot overwrite the citation file: {citations}")
    if output is not None:
        _check_target(source, "input")
        _check_target(output, "output")
        if source != output and _same_file(source, output):
            raise SourceError("The output aliases the input. Use its exact path to edit in place.")
        if citations is not None and _same_file(citations, output):
            raise SourceError(
                f"The output bibliography cannot overwrite the citation file: {citations}"
            )


class _Version(NamedTuple):
    device: int
    inode: int
    modified: int
    mode: int
    data: bytes


def _location(path: Path) -> Tuple[Path, int, int]:
    """Include the parent identity even when the destination does not yet exist."""
    parent = path.parent.stat()
    return path.resolve(), parent.st_dev, parent.st_ino


def _read(path: Path) -> _Version:
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise SourceError(f"Expected a regular file: {path}")
    return _Version(info.st_dev, info.st_ino, info.st_mtime_ns, info.st_mode, path.read_bytes())


def _existing(path: Path) -> Optional[_Version]:
    try:
        return _read(path)
    except FileNotFoundError:
        return None


def _check_version(path: Path, expected: Optional[_Version]):
    if _existing(path) != expected:
        raise SourceError(f"{path} changed since loading. Reload before saving.")


def _commit(
    path: Path, previous: Optional[_Version], data: bytes, verify: Callable[[], None]
) -> _Version:
    """Stage and verify the exact bytes on the destination's filesystem."""
    stream = NamedTemporaryFile(dir=path.parent.resolve(), delete=False)
    staged = Path(stream.name)
    try:
        with stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        verify()
        _check_target(staged, "temporary file")
        if previous:
            staged.chmod(previous.mode & 0o777)
        version = _read(staged)
        if version.data != data:
            raise SourceError(f"Could not verify temporary file for {path}")
        _check_target(path, "destination")
        _check_version(path, previous)
        os.replace(staged, path)
        return version
    except BaseException:
        staged.unlink(missing_ok=True)
        raise


def prepare_report(path: Path) -> Callable[[str], None]:
    """Bind a single report write to the destination seen before validation."""
    _check_target(path, "report")
    location = _location(path)
    previous = _existing(path)

    def verify():
        if _location(path) != location:
            raise SourceError("The report path changed since loading. Reload before saving.")

    def write(text: str):
        verify()
        _commit(path, previous, text.encode("utf-8"), verify)

    return write


def atomic_report(path: Path, text: str):
    prepare_report(path)(text)


# bibtexparser can silently treat invalid records as comments, collapse duplicate
# fields, or expand tabs. Locate spans in the original text independently, then
# require the parser to agree on each declaration, including custom types.
_NEXT = re.compile(
    r"%[^\r\n]*|(?<!\w)@|@(?=[A-Za-z]+\s*[{(])"
    r"|(?<![^\r\n])[\ufeff \t]*(?P<bare>[A-Za-z]+)\s*[{(]"
)
_KNOWN_TYPES = STANDARD_TYPES | {"online", "dataset", "software", "report", "thesis", "collection"}
_HEADER = re.compile(r"@([A-Za-z]+)\s*([{(])")
_KEY = re.compile(r"\s*([^,\s{}()]+)\s*,(\s*)")
_FIELD = re.compile(r"([A-Za-z0-9_().+-]+)\s*=\s*")
_TOKEN = re.compile(r"[A-Za-z0-9_:-]+")
_CLOSE = {"{": "}", "(": ")", '"': '"'}


def _skip_space(text: str, pos: int) -> int:
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def _end(text: str, start: int) -> int:
    """End of a literal or directive, respecting nested delimiters."""
    close = _CLOSE[text[start]]
    nested = "(" if close == ")" else "{"
    depth = 0
    pos = start + 1
    while pos < len(text):
        char = text[pos]
        if char == close and depth == 0:
            return pos + 1
        if close == ")" and char in ('"', "{"):
            pos = _end(text, pos)
            continue
        if char == nested:
            depth += 1
        elif char == _CLOSE[nested]:
            depth -= 1
            if depth < 0:
                break
        pos += 1
    raise SourceError("unterminated group")


class _Span(NamedTuple):
    start: int
    end: int
    literal: bool


def _value(text: str, start: int) -> _Span:
    pos = start
    while True:
        if text[pos : pos + 1] in ("{", '"'):
            end = _end(text, pos)
            literal = True
        else:
            token = _TOKEN.match(text, pos)
            if not token:
                raise SourceError("missing value")
            end = token.end()
            literal = token.group().isdigit()
        after = _skip_space(text, end)
        if not text.startswith("#", after):
            return _Span(start, end, literal and pos == start)
        pos = _skip_space(text, after + 1)


@dataclass
class _Record:
    key: str
    fields: Dict[str, _Span]
    separator: str
    insertion: int
    trailing_comma: bool


def _record(text: str, header: re.Match):
    key = _KEY.match(text, header.end())
    if not key:
        raise SourceError("expected a citekey and comma")
    pos = key.end()
    fields = {}
    while True:
        field = _FIELD.match(text, pos)
        if not field:
            raise SourceError("expected a field assignment")
        name = field[1].lower()
        if name in fields:
            raise SourceError(f"duplicate field {name} in {key[1]}")
        span = fields[name] = _value(text, field.end())
        pos = _skip_space(text, span.end)
        comma = text.startswith(",", pos)
        insertion = pos + 1 if comma else span.end
        if comma:
            pos = _skip_space(text, insertion)
        if text.startswith(_CLOSE[header[2]], pos):
            return _Record(key[1], fields, key[2] or " ", insertion, comma), pos + 1
        if not comma:
            raise SourceError("expected a comma or closing delimiter")


def _parse(text: str):
    """Return the parsed database, source issues, line positions and exact field spans."""
    parser = BibTexParser(ignore_nonstandard_types=False)
    parser.expect_multiple_parse = True
    db = parser.bib_database
    starts = [0] + [m.end() for m in re.finditer(r"\r\n?|\n", text)]
    issues: List[str] = []
    positions: List[int] = []
    records: Dict[str, _Record] = {}
    seen: Dict[str, str] = {}
    cursor = 0
    while True:
        orphan = _skip_space(text, cursor)
        if text.startswith(("}", ")"), orphan):
            line = bisect_right(starts, orphan)
            column = orphan - starts[line - 1] + 1
            issues.append(f"line {line}, column {column}: unparsed closing delimiter")
        token = _NEXT.search(text, cursor)
        if not token:
            break
        cursor = token.end()
        bare = token["bare"]
        start = token.start("bare") if bare else token.start()
        line = bisect_right(starts, start)
        position = f"line {line}, column {start - starts[line - 1] + 1}"
        if bare:
            # Recognize a likely record only at top level, with a citekey and field.
            bare_key = _KEY.match(text, cursor)
            if bare.lower() in _KNOWN_TYPES and bare_key and _FIELD.match(text, bare_key.end()):
                issues.append(f"{position}: unparsed {bare} declaration (missing @)")
            continue
        if token[0] != "@":
            # BibTeX may read an entry after %. Include a possible delimiter
            # across whitespace without consuming the next independent entry.
            if _HEADER.search(text, start, _skip_space(text, cursor) + 1):
                issues.append(f"{position}: unparsed declaration after % (ambiguous comment)")
            continue
        header = _HEADER.match(text, start)
        if not header or (start and text[start - 1].isalnum()):
            issues.append(f"{position}: unparsed declaration")
            continue
        kind = header[1].lower()
        count = len(db.entries)
        try:
            if kind in ("comment", "string", "preamble"):
                cursor = _end(text, header.end() - 1)
                if kind == "comment":
                    db.comments.append(text[header.end() : cursor - 1])
                    continue
                comments = len(db.comments)
                parser.parse(text[start:cursor])
                if len(db.comments) != comments or len(db.entries) != count:
                    # A malformed @string or @preamble can fall back to an entry.
                    del db.entries[count:]
                    raise SourceError("unsupported declaration")
                continue
            record, cursor = _record(text, header)
            parser.parse(text[start:cursor])
            if len(db.entries) != count + 1:
                raise SourceError("unsupported entry syntax")
            entry = db.entries[-1]
            positions.append(line)
            key = record.key
            if (
                entry["ID"] != key
                or entry["ENTRYTYPE"] != kind
                or set(entry) != set(record.fields) | {"ID", "ENTRYTYPE"}
            ):
                raise SourceError("parser and field boundaries disagree")
            if key in seen:
                issues.append(f"{position}: duplicate citekey {key} (first at {seen[key]})")
            seen.setdefault(key, position)
            records[key] = record
        except (SourceError, UndefinedString, RecursionError) as exc:
            issues.append(f"{position}: unparsed @{kind} ({exc})")
    return db, issues, positions, records


def _literal(value: str, original: str) -> str:
    if not isinstance(value, str) or re.search(r"[\x00-\x1f\x7f]", value):
        raise SourceError("Expected a single-line text value.")
    if original.isdigit() and value.isascii() and value.isdigit():
        return value
    opener = '"' if original.startswith('"') else "{"
    rendered = opener + value + _CLOSE[opener]
    if _end(rendered, 0) != len(rendered):
        raise SourceError("Unbalanced BibTeX field value.")
    return rendered


class Bibliography:
    """Review an immutable source, tracking each successful destination version."""

    def __init__(self, source: Path, output: Path, *, citations: Optional[Path] = None):
        """Keep both file versions and guard any supplied citation artifact during writes."""
        self.source, self.output = source, output
        self._citations = citations
        self._paths = _location(source), _location(output)
        self._input = _read(source)
        self._dest = self._input if source == output else _existing(output)
        self._text = self._input.data.decode("utf-8")
        self.db, self.issues, self.positions, self._records = _parse(self._text)
        self._original = {entry["ID"]: entry.copy() for entry in self.db.entries}

    def _patch(self, changes):
        expected = {key: entry.copy() for key, entry in self._original.items()}
        edits = []
        for key, fields in changes.items():
            if key not in self._records:
                raise SourceError(f"Unknown citekey: {key}")
            record = self._records[key]
            additions = []
            for field, value in fields.items():
                if (
                    not isinstance(field, str)
                    or field in ("id", "entrytype")
                    or not re.fullmatch(r"[a-z][a-z0-9_-]*", field)
                ):
                    raise SourceError(f"Unsafe field name: {field}")
                if field in record.fields:
                    if expected[key][field] == value:
                        continue
                    start, end, literal = record.fields[field]
                    if not literal:
                        raise SourceError(f"{key}.{field} uses a macro or concatenation.")
                    edits.append((start, end, _literal(value, self._text[start:end])))
                else:
                    additions.append(f"{field} = {_literal(value, '')}")
                expected[key][field] = value
            if additions:
                separator = record.separator
                added = ("," + separator).join(additions)
                added = (
                    separator + added + "," if record.trailing_comma else "," + separator + added
                )
                edits.append((record.insertion, record.insertion, added))

        # Copy each untouched interval verbatim, including the original BOM and EOLs.
        chunks = []
        cursor = 0
        for start, end, replacement in sorted(edits):
            if start < cursor or end < start:
                raise SourceError("Ambiguous BibTeX edit spans.")
            chunks.extend((self._text[cursor:start], replacement))
            cursor = end
        chunks.append(self._text[cursor:])
        return "".join(chunks), list(expected.values())

    def review_key(self, *, offline: bool) -> str:
        """Identify the loaded or last saved files independently of inode or timestamp.

        Snapshot the destination once so interim reads need no validation lock.
        Include each file's bytes just once when writing in place.
        """
        destination = self._dest
        digest = sha256(b"review-v1-offline" if offline else b"review-v1-online")
        for path, _, _ in self._paths:
            digest.update(os.fsencode(path) + b"\0")
        if self.source != self.output:
            digest.update(sha256(self._input.data).digest())
        if destination is not None:
            digest.update(sha256(destination.data).digest())
        return digest.hexdigest()

    def _check_input(self) -> None:
        """Verify the directory identities and any input not checked as the destination."""
        check_paths(self.source, self.output, citations=self._citations)
        if (_location(self.source), _location(self.output)) != self._paths:
            raise SourceError("A path changed since loading. Reload before saving.")
        if self.source != self.output:
            _check_version(self.source, self._input)

    def check_current(self) -> None:
        """Raise on external edits, including an unexpected file at a new output path."""
        self._check_input()
        _check_version(self.output, self._dest)

    def _candidate(self, changes: Dict[str, Dict[str, str]]) -> Tuple[str, BibDatabase]:
        """Patch the original spans and reject any unintended change on reparse."""
        if self.issues:
            raise SourceError("; ".join(self.issues))
        check_paths(self.source, self.output, citations=self._citations)
        if not self._original and self.source != self.output and self._dest and self._dest.data:
            raise SourceError("Cannot replace a nonempty output when the input has no entries.")
        text, expected = self._patch(changes)
        parsed, issues, _, _ = _parse(text)
        if issues or parsed.entries != expected:
            raise SourceError("Reparsing did not reproduce exactly the requested changes.")
        return text, parsed

    def preview(self, changes: Dict[str, Dict[str, str]]) -> str:
        """Diff the verified candidate against the destination, or input for a new copy."""
        text, _ = self._candidate(changes)
        self.check_current()
        try:
            before = self._text if self._dest is None else self._dest.data.decode("utf-8")
        except UnicodeDecodeError as error:
            raise SourceError(
                f"Cannot preview {self.output}: the destination is not UTF-8. "
                "Choose another --output path and reopen review."
            ) from error
        previous = self.source if self._dest is None else self.output
        # Split only at LF, preserving CRLF, the BOM and any final unterminated line.
        lines = unified_diff(
            list(StringIO(before)), list(StringIO(text)), previous.name, self.output.name
        )
        return "".join(
            line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
            for line in lines
        )

    def apply(self, changes: Dict[str, Dict[str, str]]) -> BibDatabase:
        """Apply all desired overrides relative to the original, including restores."""
        text, parsed = self._candidate(changes)
        data = text.encode("utf-8")
        if self._dest and self._dest.data == data:
            self.check_current()
        else:
            self._dest = _commit(self.output, self._dest, data, self._check_input)
        self.db = parsed
        return self.db
