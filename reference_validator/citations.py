"""Read citekeys from the supplied LaTeX auxiliary file or Biber control file."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Tuple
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


def _aux_keys(path: Path) -> Iterable[Tuple[str, bool]]:
    """Yield AUX key lists with whether their command supports biblatex aliases."""
    with path.open(encoding="utf-8-sig") as stream:
        for number, line in enumerate(stream, 1):
            match = _AUX_COMMAND.fullmatch(line.partition("%")[0].strip())
            if match is None:
                continue
            command, arguments = match.groups()
            if command == "abx@aux@nociteall" and not arguments:
                yield "*", True
                continue
            keys = _AUX_KEYS.fullmatch(arguments)
            if keys is None and command != "citation":
                keys = _AUX_SECTION_KEYS.fullmatch(arguments)
            if keys is None or command == "abx@aux@nociteall":
                raise ValueError(f"Malformed \\{command} on line {number}")
            yield keys[1], command != "citation"


def _bcf_keys(path: Path) -> Iterable[Tuple[str, bool]]:
    """Yield alias-aware Biber citekeys and members of dynamic entry sets."""
    parser = ElementTree.XMLParser(target=_BiberTree())
    try:
        root = ElementTree.parse(path, parser=parser).getroot()
    except LookupError as error:
        raise ValueError(str(error)) from error
    namespace, separator, local_name = root.tag.rpartition("}")
    if local_name != "controlfile":
        raise ValueError("Expected a Biber controlfile XML root")
    records = list(root.iter(f"{namespace}{separator}citekey"))
    sets = {record.text for record in records if record.get("type") == "set"}
    for record in records:
        if record.get("type") == "set":
            yield record.get("members", ""), True
        elif record.text and record.text not in sets:
            yield record.text, True


def check_citations(
    path: Path, bibliography_keys: Iterable[str], *, ids_fields: Iterable[str] = ()
) -> CitationCheck:
    """Compare manuscript keys, using bibliography ids fields for biblatex and Biber."""
    try:
        if path.suffix.lower() == ".aux":
            records = _aux_keys(path)
        elif path.suffix.lower() == ".bcf":
            records = _bcf_keys(path)
        else:
            raise ValueError("Citation file must have an .aux or .bcf extension")
        if not path.is_file():
            raise ValueError("Citation file must be a readable regular file")
        known = set(bibliography_keys)
        aliases = {key.strip() for field in ids_fields for key in field.split(",")}
        keys = {}
        undefined = set()
        wildcard = False
        for record, supports_aliases in records:
            for key in map(str.strip, record.split(",")):
                if key == "*":
                    wildcard = True
                elif key:
                    keys[key] = None
                    if key not in known and (not supports_aliases or key not in aliases):
                        undefined.add(key)
        return CitationCheck(
            str(path), list(keys), [key for key in keys if key in undefined], wildcard
        )
    except (OSError, ValueError, ElementTree.ParseError) as error:
        return CitationCheck(str(path), [], [], error=str(error))
