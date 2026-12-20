"""Read citekeys from the supplied LaTeX auxiliary file or Biber control file."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List
from xml.etree import ElementTree

__all__ = ["CitationCheck", "check_citations"]

_AUX_COMMAND = re.compile(
    r"\\(citation|abx@aux@cite|abx@aux@nocite|abx@aux@nociteall)(?![a-zA-Z@])(.*)"
)
_AUX_KEYS = re.compile(r"\s*\{([^{}]*)\}\s*")
_AUX_SECTION_KEYS = re.compile(r"\s*\{\d+\}\s*\{([^{}]*)\}\s*")


@dataclass
class CitationCheck:
    """Cited and undefined keys in first-citation order, or an artifact error."""

    path: str
    keys: List[str]
    undefined: List[str]
    wildcard: bool = False
    error: str = ""


class _BiberTree(ElementTree.TreeBuilder):
    """Build a Biber XML tree without accepting document type declarations."""

    def doctype(self, name, pubid, system):
        """Refuse a DTD before the parser reads any citation keys."""
        raise ValueError("Biber control files must not contain a DOCTYPE")


def _aux_keys(path: Path) -> Iterable[str]:
    """Yield key lists from classic BibTeX and biblatex AUX records."""
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            match = _AUX_COMMAND.fullmatch(line.partition("%")[0].strip())
            if match is None:
                continue
            command, arguments = match.groups()
            if command == "abx@aux@nociteall" and not arguments:
                yield "*"
                continue
            keys = _AUX_KEYS.fullmatch(arguments)
            if keys is None and command != "citation":
                keys = _AUX_SECTION_KEYS.fullmatch(arguments)
            if keys is None or command == "abx@aux@nociteall":
                raise ValueError(f"Malformed \\{command} on line {number}")
            yield keys[1]


def _bcf_keys(path: Path) -> Iterable[str]:
    """Yield Biber citekeys and explicit members of dynamic entry sets."""
    parser = ElementTree.XMLParser(target=_BiberTree())
    root = ElementTree.parse(path, parser=parser).getroot()
    namespace, separator, local_name = root.tag.rpartition("}")
    if local_name != "controlfile":
        raise ValueError("Expected a Biber controlfile XML root")
    records = list(root.iter(f"{namespace}{separator}citekey"))
    sets = {record.text for record in records if record.get("type") == "set"}
    for record in records:
        if record.get("type") == "set":
            yield record.get("members", "")
        elif record.text and record.text not in sets:
            yield record.text


def check_citations(path: Path, bibliography_keys: Iterable[str]) -> CitationCheck:
    """Check explicit citations from one supplied artifact against bibliography keys."""
    try:
        if path.suffix.lower() == ".aux":
            records = _aux_keys(path)
        elif path.suffix.lower() == ".bcf":
            records = _bcf_keys(path)
        else:
            raise ValueError("Citation file must have an .aux or .bcf extension")
        if not path.is_file():
            raise ValueError("Citation file must be a readable regular file")
        keys = {}
        wildcard = False
        for record in records:
            for key in map(str.strip, record.split(",")):
                if key == "*":
                    wildcard = True
                elif key:
                    keys[key] = None
        known = set(bibliography_keys)
        return CitationCheck(
            str(path), list(keys), [key for key in keys if key not in known], wildcard
        )
    except (OSError, ValueError, ElementTree.ParseError) as error:
        return CitationCheck(str(path), [], [], error=str(error))
