"""BibTeX field conventions for linting and legacy formatting helpers."""

import re
from dataclasses import dataclass
from typing import ClassVar, Dict, List, Optional, Set, TypedDict

from .matching import identifiers


@dataclass
class BibEntry:
    entry_type: str
    citekey: str
    fields: Dict[str, str]


@dataclass
class LintMessage:
    level: str  # "error", "warning", "info"
    code: str
    message: str
    field: Optional[str] = None


class _FieldSchema(TypedDict):
    common: Dict[str, List[str]]
    types: Dict[str, Dict[str, List[str]]]
    strongly_recommended: Dict[str, List[str]]


class SchemaMixin:
    """Build a separate lint view without changing the author's record."""

    FIELD_SCHEMA: ClassVar[_FieldSchema] = {
        "common": {
            "core": [
                "author",
                "editor",
                "title",
                "year",
                "month",
                "note",
                "key",
                "crossref",
            ],
            "extended": [
                "doi",
                "url",
                "urldate",
                "eprint",
                "archiveprefix",
                "primaryclass",
                "isbn",
                "issn",
                "language",
                "keywords",
                "file",  # Kept from previous common fields as it's useful
            ],
        },
        "types": {
            "article": {
                "required": ["author", "title", "journal", "year"],
                "optional": ["volume", "number", "pages", "month", "note"],
                "extended": ["doi", "url", "urldate", "issn"],
            },
            "book": {
                "required_any": ["author", "editor"],
                "required": ["title", "year"],
                "optional": [
                    "volume",
                    "number",
                    "series",
                    "address",
                    "edition",
                    "month",
                    "note",
                    "publisher",
                ],
                "extended": ["doi", "url", "urldate", "isbn"],
            },
            "inproceedings": {
                "required": ["author", "title", "booktitle", "year", "pages"],
                "optional": [
                    "editor",
                    "volume",
                    "number",
                    "series",
                    "publisher",
                    "organization",
                    "address",
                    "month",
                    "note",
                ],
                "extended": ["doi", "url", "urldate", "isbn"],
            },
            "proceedings": {
                "required": ["title", "year"],
                "optional": [
                    "editor",
                    "volume",
                    "number",
                    "series",
                    "publisher",
                    "organization",
                    "address",
                    "month",
                    "note",
                ],
                "extended": ["doi", "url", "urldate", "isbn"],
            },
            "incollection": {
                "required": ["author", "title", "booktitle", "year", "pages"],
                "optional": [
                    "publisher",
                    "editor",
                    "volume",
                    "number",
                    "series",
                    "type",
                    "chapter",
                    "address",
                    "edition",
                    "month",
                    "note",
                ],
                "extended": ["doi", "url", "urldate", "isbn"],
            },
            "inbook": {
                "required_any": ["author", "editor"],
                "required": ["title", "year", "chapter", "pages"],
                "optional": [
                    "volume",
                    "number",
                    "series",
                    "address",
                    "edition",
                    "month",
                    "note",
                    "publisher",
                ],
                "extended": ["doi", "url", "urldate", "isbn"],
            },
            "techreport": {
                "required": ["author", "title", "institution", "year"],
                "optional": ["type", "number", "address", "month", "note"],
                "extended": ["doi", "url", "urldate"],
            },
            "manual": {
                "required": ["title", "year"],
                "optional": [
                    "author",
                    "organization",
                    "address",
                    "edition",
                    "month",
                    "note",
                ],
                "extended": ["doi", "url", "urldate"],
            },
            "mastersthesis": {
                "required": ["author", "title", "school", "year"],
                "optional": ["type", "address", "month", "note"],
                "extended": ["doi", "url", "urldate"],
            },
            "phdthesis": {
                "required": ["author", "title", "school", "year"],
                "optional": ["type", "address", "month", "note"],
                "extended": ["doi", "url", "urldate"],
            },
            "booklet": {
                "required": ["title", "year"],
                "optional": [
                    "author",
                    "howpublished",
                    "address",
                    "month",
                    "note",
                ],
                "extended": ["doi", "url", "urldate"],
            },
            "unpublished": {
                "required": ["author", "title", "note", "year"],
                "optional": ["month"],
                "extended": [
                    "doi",
                    "url",
                    "urldate",
                    "eprint",
                    "archiveprefix",
                    "primaryclass",
                ],
            },
            "misc": {
                "required": ["year"],
                "optional": [
                    "author",
                    "title",
                    "howpublished",
                    "month",
                    "note",
                ],
                "extended": [
                    "doi",
                    "url",
                    "urldate",
                    "eprint",
                    "archiveprefix",
                    "primaryclass",
                ],
            },
        },
        "strongly_recommended": {
            "inproceedings": ["pages"],
            "incollection": ["pages", "chapter"],
            "inbook": ["chapter", "pages"],
            "article": ["volume", "pages"],
            "techreport": ["number"],
        },
    }

    def _compile_schemas(self) -> None:
        """Collect field groups used by the lint rules and public schema API."""
        self.ALLOWED_FIELDS: Dict[str, Set[str]] = {}
        self.REQUIRED_FIELDS: Dict[str, List[str]] = {}
        self.REQUIRED_ANY_FIELDS: Dict[str, List[List[str]]] = {}
        common = self.FIELD_SCHEMA["common"]
        self.COMMON_FIELDS = {"ID", "ENTRYTYPE", *common["core"], *common["extended"]}
        self.STRONGLY_RECOMMENDED_FIELDS = self.FIELD_SCHEMA["strongly_recommended"]

        for kind, schema in self.FIELD_SCHEMA["types"].items():
            self.REQUIRED_FIELDS[kind] = schema.get("required", [])
            self.REQUIRED_ANY_FIELDS[kind] = [
                schema[group] for group in ("required_any", "required_any_2") if group in schema
            ]
            self.ALLOWED_FIELDS[kind] = self.COMMON_FIELDS.union(*schema.values())

    def normalize_entry(self, entry: BibEntry) -> BibEntry:
        """Map aliases for schema checks only. Never infer a publication type."""
        fields = entry.fields.copy()
        for alias, name in (("journaltitle", "journal"), ("location", "address")):
            if alias in fields:
                fields.setdefault(name, fields.pop(alias))
        if "date" in fields:
            year = re.search(r"\d{4}", fields.pop("date"))
            if year:
                fields.setdefault("year", year.group())
        if "doi" in fields:
            fields["doi"] = self.normalize_doi(fields["doi"])
        aliases = {"conference": "inproceedings", "online": "misc", "report": "techreport"}
        kind = entry.entry_type.lower()
        return BibEntry(aliases.get(kind, kind), entry.citekey, fields)

    def normalize_doi(self, doi: str) -> str:
        """Remove a DOI label or resolver prefix, preserving the suffix."""
        return re.sub(
            r"^(?:doi:\s*)?(?:https?://(?:dx\.)?doi\.org/)?",
            "",
            (doi or "").strip(),
            flags=re.IGNORECASE,
        ).strip()

    def validate_entry_schema(self, entry: BibEntry) -> List[LintMessage]:
        """
        Validate entry against schema rules.
        """
        messages = []
        fields = entry.fields
        entry_type = entry.entry_type

        # 1. Required Fields
        required = self.REQUIRED_FIELDS.get(entry_type, [])
        for req_field in required:
            if not fields.get(req_field, "").strip():
                messages.append(
                    LintMessage(
                        level="error",
                        code="missing_required",
                        message=f"Missing required field: {req_field}",
                        field=req_field,
                    )
                )

        # 2. Required Any Fields
        req_any = self.REQUIRED_ANY_FIELDS.get(entry_type, [])
        for group in req_any:
            # Check if at least one field in the group exists
            if not any(fields.get(f, "").strip() for f in group):
                messages.append(
                    LintMessage(
                        level="error",
                        code="missing_required_any",
                        message=f"Missing one of required fields: {', '.join(group)}",
                    )
                )

        # 3. Strongly Recommended Fields
        recommended = self.STRONGLY_RECOMMENDED_FIELDS.get(entry_type, [])
        for rec_field in recommended:
            if rec_field not in required and not fields.get(rec_field, "").strip():
                messages.append(
                    LintMessage(
                        level="warning",
                        code="missing_recommended",
                        message=f"Missing recommended field: {rec_field}",
                        field=rec_field,
                    )
                )

        # Venue Unstructured Warning
        # If booktitle is missing, but venue info seems present in note/howpublished
        if "booktitle" not in fields and entry_type in ["inproceedings", "proceedings"]:
            # Check note or howpublished for venue keywords
            venue_indicators = [
                "submitted to",
                "presented at",
                "conference",
                "workshop",
                "symposium",
                "proceedings",
            ]
            potential_venue = fields.get("note", "") + " " + fields.get("howpublished", "")
            if any(ind in potential_venue.lower() for ind in venue_indicators):
                messages.append(
                    LintMessage(
                        level="warning",
                        code="venue_unstructured",
                        message="Venue information found in note/howpublished but 'booktitle' is missing",
                    )
                )

        return messages

    def extract_arxiv_id(self, entry: Dict) -> Optional[str]:
        """Return an unversioned ID for legacy callers when unambiguous."""
        _, ids, _ = identifiers(entry)
        if len(ids) == 1:
            return re.sub(r"v\d+$", "", next(iter(ids)))
        return None

    def format_author_list(self, authors: List[str]) -> str:
        """Convert author list to BibTeX format"""
        formatted = []
        for author in authors:
            # Handle "First Last" or "Last, First" formats
            if "," in author:
                formatted.append(author.strip())
            else:
                # Split by space and reverse
                parts = author.strip().split()
                if len(parts) >= 2:
                    last = parts[-1]
                    first = " ".join(parts[:-1])
                    formatted.append(f"{last}, {first}")
                else:
                    formatted.append(author.strip())
        return " and ".join(formatted)

    def format_crossref_author_list(self, authors: List[Dict]) -> str:
        """Convert Crossref author list to BibTeX format"""
        formatted = []
        for author in authors:
            given = author.get("given", "")
            family = author.get("family", "")
            if given and family:
                formatted.append(f"{family}, {given}")
            elif family:
                formatted.append(family)
        return " and ".join(formatted)

    def format_date(self, date_parts: List[List[int]]) -> Optional[str]:
        """Extract year from date-parts"""
        if date_parts and len(date_parts[0]) > 0:
            return str(date_parts[0][0])
        return None

    def extract_string_from_api_value(self, api_value) -> str:
        """Extract string from API value (handles list format)"""
        if isinstance(api_value, list):
            if len(api_value) > 0:
                return str(api_value[0]).strip()
            return ""
        return str(api_value).strip()

    def normalize_string_for_comparison(self, s: str, field_name: str = "") -> str:
        """
        Normalize string for comparison according to BibTeX conventions

        Normalizations:
        - Remove LaTeX braces { }
        - Remove leading/trailing whitespace
        - Decode HTML entities (&amp; -> &)
        - For title: lowercase for comparison
        - For ISSN: remove hyphens and take first if multiple (0378-7788, 1476-4687 -> 03787788)
        - For DOI: lowercase for comparison
        """
        if not s:
            return ""

        # Special handling for ENTRYTYPE
        if field_name == "entrytype" or field_name == "ENTRYTYPE":
            return s.lower().strip()

        # Handle list format (should be extracted before this, but safety check)
        if isinstance(s, list):
            if len(s) > 0:
                s = str(s[0])
            else:
                return ""

        s = str(s)
        # Remove LaTeX braces
        s = re.sub(r"[{}]", "", s)
        # Normalize LaTeX escaped characters
        s = s.replace("\\&", "&").replace("\\%", "%").replace("\\$", "$").replace("\\#", "#")
        # Decode HTML entities
        s = s.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"')
        s = s.strip()

        if field_name == "issn":
            return s.split(",")[0].strip().replace("-", "").lower()
        if field_name in ("title", "doi", "author", "journal"):
            return s.lower()
        return s

    def map_api_type_to_bibtex(self, api_type: str, source: str = "crossref") -> str:
        """
        Map API entry type to BibTeX entry type
        """
        if not api_type:
            return "misc"

        api_type = str(api_type).lower().strip()

        if source == "crossref":
            # https://api.crossref.org/types
            mapping = {
                "journal-article": "article",
                "proceedings-article": "inproceedings",
                "book": "book",
                "book-chapter": "incollection",  # or inbook
                "dissertation": "phdthesis",
                "monograph": "book",
                "report": "techreport",
                "reference-entry": "incollection",
                "posted-content": "misc",  # Preprints
            }
            return mapping.get(api_type, "misc")

        elif source == "openalex":
            mapping = {
                "article": "article",
                "book-chapter": "incollection",
                "book": "book",
                "dissertation": "phdthesis",
                "preprint": "misc",
                "report": "techreport",
            }
            return mapping.get(api_type, "misc")

        elif source == "arxiv":
            return "article"

        elif source == "dblp":
            # DBLP types: Article, InProceedings, Book, InCollection, PhdThesis, MastersThesis, Proceedings
            mapping = {
                "article": "article",
                "inproceedings": "inproceedings",
                "book": "book",
                "incollection": "incollection",
                "phdthesis": "phdthesis",
                "mastersthesis": "mastersthesis",
                "proceedings": "proceedings",
            }
            return mapping.get(api_type, "misc")

        return "misc"
