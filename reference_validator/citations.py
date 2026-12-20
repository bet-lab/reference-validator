"""Read citekeys from the supplied LaTeX auxiliary file or Biber control file."""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Set, Tuple
from xml.etree import ElementTree

__all__ = ["CitationCheck", "check_citations", "review_citations"]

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
    """Skip section-local set names in ordinary citations and check every set member."""
    parser = ElementTree.XMLParser(target=_BiberTree())
    try:
        root = ElementTree.parse(path, parser=parser).getroot()
    except LookupError as error:
        raise ValueError(str(error)) from error
    namespace, separator, local_name = root.tag.rpartition("}")
    if local_name != "controlfile":
        raise ValueError("Expected a Biber controlfile XML root")
    citekey = f"{namespace}{separator}citekey"
    records = list(root.iter(citekey))
    # Biber can split a numbered reference section across several XML elements.
    sections = {
        record: section.get("number") or section
        for section in root.iter(f"{namespace}{separator}section")
        for record in section.findall(citekey)
    }
    sets = {
        (sections.get(record), record.text.strip())
        for record in records
        if record.get("type") == "set" and record.text
    }
    for record in records:
        if record.get("type") == "set":
            yield record.get("members", ""), True
            continue
        for key in map(str.strip, (record.text or "").split(",")):
            if key and (sections.get(record), key) not in sets:
                yield key, True


def check_citations(
    path: Path, bibliography_keys: Iterable[str], *, ids_fields: Iterable[str] = ()
) -> CitationCheck:
    """Compare manuscript keys, using bibliography ids fields for biblatex and Biber."""
    # The CLI supplies flat alias lists, so only membership is known there.
    aliases: Dict[str, Set[str]] = {
        key.strip(): set() for field in ids_fields for key in field.split(",")
    }
    check, _ = _compare(path, bibliography_keys, aliases)
    return check


def review_citations(path: Path, entries: Iterable[Mapping[str, str]]) -> dict:
    """Report uncited bibliography keys in source order when the artifact permits it."""
    keys: Dict[str, None] = {}
    aliases: Dict[str, Set[str]] = {}
    for entry in entries:
        key = entry["ID"]
        keys[key] = None
        for alias in map(str.strip, entry.get("ids", "").split(",")):
            if alias:
                aliases.setdefault(alias, set()).add(key)
    check, used = _compare(path, keys, aliases)
    unused = [] if check.error or check.wildcard else [key for key in keys if key not in used]
    return {
        "file": path.name,
        "keys": check.keys,
        "undefined": check.undefined,
        "unused": unused,
        "wildcard": check.wildcard,
        "error": check.error,
    }


def _compare(
    path: Path, bibliography_keys: Iterable[str], aliases: Mapping[str, Set[str]]
) -> Tuple[CitationCheck, Set[str]]:
    """Track canonical entries without guessing which owner a shared alias refers to."""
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
        keys: Dict[str, None] = {}
        used = set()
        undefined = set()
        ambiguous: Dict[str, str] = {}
        wildcard = False
        for record, supports_aliases in records:
            for key in map(str.strip, record.split(",")):
                if key == "*":
                    wildcard = True
                elif key:
                    keys[key] = None
                    if key in known:
                        used.add(key)
                    elif supports_aliases and key in aliases:
                        owners = aliases[key]
                        if len(owners) > 1:
                            ambiguous[key] = (
                                f"Ambiguous citation alias '{key}' appears in the ids fields "
                                f"of {', '.join(sorted(owners))}."
                            )
                        else:
                            used.update(owners)
                    else:
                        undefined.add(key)
        check = CitationCheck(
            str(path), list(keys), [key for key in keys if key in undefined], wildcard
        )
        if ambiguous:
            check.error = " ".join(ambiguous.values()) + (
                " Keep each alias on just one entry and recompile the manuscript."
            )
        return check, used
    except (OSError, ValueError, ElementTree.ParseError) as error:
        return CitationCheck(str(path), [], [], error=str(error)), set()
