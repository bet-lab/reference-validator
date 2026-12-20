"""Pure decisions about publication identity and permitted field changes."""

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Dict, List, Optional


@dataclass
class Evidence:
    """One provider outcome, including any additional search hits in rank order."""

    status: str
    data: Dict[str, str] = field(default_factory=dict)
    reason: str = ""
    method: str = ""
    identifier: str = ""
    alternatives: List[Dict[str, str]] = field(default_factory=list)


@dataclass
class Proposal:
    field: str
    original: str
    value: str
    source: str
    reason: str
    automatic: bool
    selectable: bool


@dataclass
class Decision:
    status: str
    reason: str
    doi_valid: bool = False
    arxiv_valid: bool = False
    proposals: List[Proposal] = field(default_factory=list)


REGISTRIES = ("crossref", "datacite", "zenodo")
IDENTITY = ("title", "author", "year")
DOI_LINK = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.IGNORECASE)
ARXIV = r"\d{4}\.\d{4,5}(?:v\d+)?"
ARXIV_DOI = re.compile(r"10\.48550/arxiv\.(" + ARXIV + r")", re.IGNORECASE)
TEX_SPACE = re.compile(
    r"~|\\(?:[ ,;:!]|(?:nobreakspace|thinspace|enspace|space|quad|qquad)(?![a-zA-Z]))"
)
ARXIV_LABEL = r"\barxiv(?:\s+(?:preprint|e-?prints?))?"
ARXIV_PATH = r"\barxiv\.org/(?:abs|pdf)/"
ARXIV_FIELDS = ("eprint", "note", "url", "journal", "journaltitle")
ARXIV_REFERENCE = re.compile(
    rf"(?:{ARXIV_LABEL}(?:\s*[:,]\s*|\s+)|{ARXIV_PATH})"
    rf"({ARXIV})(?=(?:\.pdf)?(?:$|[?#\s,;:)\]]|\.(?:$|\s)))"
    r"(?!\s*(?:[.-]?v(?:ersion)?\s*\d|\\))",
    re.IGNORECASE,
)
ARXIV_UNPARSED = re.compile(
    rf"{ARXIV_PATH}|{ARXIV_LABEL}(?:\s*[:：]|[,\s(\[]*(?:\d{{4}}[.\d]|\\))"
    r"|\d{4}\s*\.\s*\d|/\d{7}",
    re.IGNORECASE,
)
GRANT_NUMBER = re.compile(r"\bgrant(?:\s+(?:no\.?|number|id))?[\s:#]+\d{4}\.\d+\b", re.IGNORECASE)


def _identifier_text(value):
    """Interpret familiar TeX spaces only while locating identifiers."""
    # Keep the boundary between a command name and the enclosed reference.
    value = re.sub(r"\\[A-Za-z]+(?=\{)", r"\g<0> ", value)
    return TEX_SPACE.sub(" ", value).replace("{", "").replace("}", "").replace(r"\#", "#")


def normalize_doi(value):
    value = re.sub(r"^doi:\s*", "", value.strip(), flags=re.IGNORECASE)
    return DOI_LINK.sub("", value, count=1).strip().lower()


def valid_doi(value):
    return bool(re.fullmatch(r"10\.\d{4,9}/[^\s{}\\]+", value))


def identifiers(fields):
    """Keep explicit versions. Two distinct identifiers can signal a mixed citation."""
    dois = {normalize_doi(fields.get("doi", ""))}
    url = fields.get("url", "").strip()
    if DOI_LINK.match(url):
        dois.add(normalize_doi(url))
    dois.discard("")
    ids = set()
    for doi in dois:
        match = ARXIV_DOI.fullmatch(doi)
        if match:
            ids.add(match.group(1))
    for key in ARXIV_FIELDS:
        text = _identifier_text(fields.get(key, ""))
        ids.update(match.lower() for match in ARXIV_REFERENCE.findall(text))
    eprint = _identifier_text(fields.get("eprint", "")).strip().lower()
    if re.fullmatch(ARXIV, eprint):
        ids.add(eprint)
    pmids = {fields.get(key, "").strip() for key in ("pmid", "pubmed")} - {""}
    return dois, ids, pmids


def identifier_issue(fields, groups):
    """Local contradictions are reportable even when lookups are disabled."""
    if any(len(group) > 1 for group in groups):
        return "Conflicting identifiers in the bibliography"
    dois, ids, pmids = groups
    if any(not valid_doi(d) for d in dois) or (fields.get("doi") and not dois):
        return "Invalid DOI format"
    if any(not p.isdigit() for p in pmids):
        return "Invalid PubMed identifier format"
    for key in ARXIV_FIELDS:
        text = _identifier_text(fields.get(key, ""))
        if "arxiv" not in text.lower():
            continue
        # Another ID in a list may have no second label. Keep legacy archive/number
        # references and unmatched modern numbers out of automatic discovery.
        remaining = GRANT_NUMBER.sub(" ", ARXIV_REFERENCE.sub(" ", text))
        if ARXIV_UNPARSED.search(remaining):
            return f"Unrecognized arXiv identifier in {key}"
    if ids and (pmids or any(not ARXIV_DOI.fullmatch(d) for d in dois)):
        return "Preprint and publication identifiers require separate review"
    archives = {fields.get(key, "").lower() for key in ("archiveprefix", "eprinttype")} - {""}
    if ids and archives - {"arxiv"}:
        return "Conflicting eprint archives"
    eprint = _identifier_text(fields.get("eprint", "")).strip()
    if (
        eprint
        and ("arxiv" in archives or re.match(r"\d{4}\.", eprint))
        and not re.fullmatch(ARXIV, eprint, re.IGNORECASE)
        and not ARXIV_REFERENCE.search(eprint)
    ):
        return "Unrecognized arXiv identifier"
    return ""


def _text(value, *, title=False):
    # TeX commands and math are case-sensitive, and grouping can change meaning.
    # Require literal agreement rather than trying to interpret part of a formula.
    if re.search(r"[\\$^_]", value):
        return value.strip()
    value = unicodedata.normalize("NFC", value).replace("{", "").replace("}", "")
    value = " ".join(value.casefold().split())
    return value.rstrip(".") if title else value


def _authors(value):
    def name(part):
        parts = [s.strip() for s in part.split(",")]
        if len(parts) == 2:
            return parts[1] + " " + parts[0]
        return part

    return tuple(name(part) for part in _text(value).split(" and "))


def _identity(data):
    return (
        _text(data.get("title", ""), title=True),
        _authors(data.get("author", "")) if _text(data.get("author", "")) else (),
        data.get("year", "").strip() or data.get("date", "")[:4],
    )


def _complete(identity):
    return all(identity) and bool(re.fullmatch(r"\d{4}", identity[2]))


def _search_hits(evidence):
    for source in sorted(evidence):
        result = evidence[source]
        if result.status == "found" and result.method in ("title", "pmid"):
            yield result.data
            yield from result.alternatives


def discover(fields, evidence):
    """Choose at most one identifier to verify. Never use an unrelated top hit."""
    local = _identity(fields)
    if not _complete(local):
        return "", ""
    hits = [hit for hit in _search_hits(evidence) if _identity(hit) == local]
    dois = {normalize_doi(hit["doi"]) for hit in hits if hit.get("doi")}
    ids = {hit["eprint"] for hit in hits if hit.get("eprint")}
    if len(dois) == 1:
        doi = next(iter(dois))
        match = ARXIV_DOI.fullmatch(doi)
        if match and not ids - {match[1]}:
            return doi, match[1]
        if not ids and valid_doi(doi):
            return doi, ""
    if len(ids) == 1 and not dois:
        arxiv = next(iter(ids))
        if re.fullmatch(ARXIV, arxiv):
            return "", arxiv
    return "", ""


def _kind(data):
    if data.get("eprinttype", "").lower() == "arxiv" or ARXIV_DOI.fullmatch(data.get("doi", "")):
        return "preprint"
    return {
        "postedcontent": "preprint",
        "preprint": "preprint",
        "journalarticle": "article",
        "article": "article",
        "proceedingsarticle": "inproceedings",
        "conferencepaper": "inproceedings",
        "bookchapter": "incollection",
        "book": "book",
        "dataset": "dataset",
        "software": "software",
    }.get(data.get("type", "").lower().replace("-", ""))


def _version_conflict(fields, data):
    """Reject evidence for a different edition, medium or publication stage."""
    kind = _kind(data)
    entrytype = fields.get("ENTRYTYPE", "").lower()
    entrytype = {"conference": "inproceedings", "inbook": "incollection"}.get(entrytype, entrytype)
    journal = fields.get("journal") or fields.get("journaltitle", "")
    preprint = (
        "arxiv" in journal.lower()
        or "preprint" in journal.lower()
        or "preprint" in fields.get("note", "").lower()
        or fields.get("eprinttype", "").lower() == "arxiv"
        or fields.get("archiveprefix", "").lower() == "arxiv"
        or bool(identifiers(fields)[1])
    )
    if kind == "preprint" and (
        (journal and "arxiv" not in journal.lower())
        or fields.get("booktitle")
        or entrytype in ("conference", "inproceedings", "book", "incollection")
        or (entrytype == "article" and not preprint)
    ):
        return True
    if preprint and kind != "preprint":
        return True
    if kind and kind != "preprint" and entrytype not in ("", "misc", kind):
        return True
    if not fields.get("doi") and not fields.get("pmid"):
        if journal and data.get("journal") and _text(data["journal"]) != _text(journal):
            return True
        if any(
            data.get(k) and fields.get(k) and _text(data[k]) != _text(fields[k])
            for k in ("booktitle", "volume", "number")
        ):
            return True
    return any(
        fields.get(key) and data.get(key) and _text(fields[key]) != _text(data[key])
        for key in ("edition", "version", "isbn")
    )


def _publication_text(value: str) -> Optional[str]:
    """Encode plain provider text once, declining markup and ambiguous TeX syntax."""
    if (
        not value.strip()
        or re.search(r"[\x00-\x1f\x7f{}<>^~]|\\(?![&%#$_])", value)
        or re.search(r"&(?:[a-zA-Z][a-zA-Z0-9]*|#\d+|#[xX][0-9a-fA-F]+);", value)
        or len(re.findall(r"(?<!\\)\$", value)) > 1
    ):
        return None
    return re.sub(r"(?<!\\)([&%#$_])", r"\\\1", value)


def _propose(fields, records, reason, arxiv):
    """Build writable candidates from confirmed records, keeping raw evidence intact."""
    permitted = (
        "doi",
        "journal",
        "booktitle",
        "publisher",
        "volume",
        "number",
        "pages",
        "issn",
        "isbn",
        "url",
    )
    choices = {}
    unsupported = set()
    for source, data in records:
        names = ("eprint", "eprinttype") if source == "arxiv" else permitted
        for name in names:
            # Do not pin a version when the citation requested the unversioned ID.
            value = arxiv if name == "eprint" else data.get(name, "")
            if not value or (source == "pubmed" and name == "doi"):
                continue
            if name == "journal" and "journaltitle" in fields:
                continue
            if name == "eprinttype" and "archiveprefix" in fields:
                continue
            original = fields.get(name, "")
            if name not in ("doi", "url", "eprint", "eprinttype"):
                encoded = _publication_text(value)
                if encoded is None:
                    # Dropping one provider alone could turn a dispute into an automatic edit.
                    unsupported.add(name)
                    continue
                if _text(value) == _text(original):
                    continue
                value = encoded
            if _text(value) == _text(original):
                continue
            if original and name in ("doi", "eprint", "eprinttype"):
                continue
            choices.setdefault(name, {}).setdefault(value, source)
    proposals = []
    for name, options in choices.items():
        if name in unsupported:
            continue
        original = fields.get(name, "")
        why = reason
        if len(options) > 1:
            why += f". Providers disagree on {name}"
        for value, source in options.items():
            automatic = not original and len(options) == 1
            proposals.append(Proposal(name, original, value, source, why, automatic, True))
    return proposals


def assess(fields: dict, evidence: dict) -> Decision:
    """Separate successful resolution from authorship, version and work checks."""
    groups = identifiers(fields)
    issue = identifier_issue(fields, groups)
    if issue:
        return Decision("review", issue)
    inheritance = [key for key in ("crossref", "xdata") if key in fields]
    if not inheritance and all(e.status == "skipped" for e in evidence.values()):
        return Decision("skipped", "No lookup performed")
    doi, arxiv, pmid = (next(iter(group), "") for group in groups)
    if not (doi or arxiv):
        doi, arxiv = discover(fields, evidence)

    records = []
    doi_valid = arxiv_valid = pmid_valid = False
    wrong_identifier = False
    for source in REGISTRIES + ("arxiv", "pubmed"):
        item = evidence.get(source)
        if not item or item.status != "found":
            continue
        data = item.data
        if source in REGISTRIES:
            valid = (
                item.method == "doi"
                and valid_doi(doi)
                and doi == normalize_doi(item.identifier) == normalize_doi(data.get("doi", ""))
            )
            doi_valid |= valid
        elif source == "arxiv":
            returned = data.get("eprint", "")
            valid = (
                item.method == "arxiv"
                and bool(arxiv)
                and item.identifier == arxiv
                and (returned == arxiv or re.sub(r"v\d+$", "", returned) == arxiv)
            )
            arxiv_valid |= valid
        else:
            valid = (
                item.method == "pmid" and bool(pmid) and item.identifier == pmid == data.get("pmid")
            )
            pmid_valid |= valid
        if valid:
            records.append((source, data))
        else:
            wrong_identifier = True

    def decision(status, reason):
        return Decision(status, reason, doi_valid, arxiv_valid)

    if inheritance:
        return decision("review", f"Fields may be inherited via {', '.join(inheritance)}")
    if wrong_identifier:
        return decision("review", "Returned identifier does not match the lookup")
    if any(e.status == "failed" for e in evidence.values()):
        return decision("unverified", "A provider lookup failed")
    if arxiv and (pmid or (doi and not ARXIV_DOI.fullmatch(doi))):
        return decision("review", "Preprint and publication identifiers require separate review")
    if (
        not records
        or (doi and not doi_valid)
        or (arxiv and not arxiv_valid)
        or (pmid and not pmid_valid)
    ):
        if any(e.status == "found" for e in evidence.values()):
            return decision(
                "review", "No independently confirmed, unique identifier for the candidate"
            )
        return decision("unverified", "No matching identifier found")

    local = _identity(fields)
    if fields.get("year") and fields.get("date") and fields["date"][:4] != local[2]:
        return decision("review", "Local year and date disagree")
    for key in ("edition", "version", "isbn"):
        if len({_text(data[key]) for _, data in records if data.get(key)}) > 1:
            return decision("review", f"Providers disagree on {key}")
    kinds = {_kind(data) for _, data in records} - {None}
    if len(kinds) > 1:
        return decision("review", "Providers describe different publication types")
    for source, data in records:
        identity = _identity(data)
        if not _complete(local) or not _complete(identity):
            return decision("review", "Need title, author and year from both records")
        if identity != local:
            conflicts = [k for k, a, b in zip(IDENTITY, local, identity) if a != b]
            return decision("mismatch", f"{source} disagrees on {', '.join(conflicts)}")
        if source != "arxiv":
            returned_dois, returned_arxiv, _ = identifiers(data)
            if returned_dois - {doi} or returned_arxiv - {arxiv}:
                return decision("review", "Provider supplied conflicting identifiers")
        if _version_conflict(fields, data):
            return decision("review", "Possible different edition or publication type")

    for hit in _search_hits(evidence):
        if _identity(hit)[0] != local[0]:
            continue
        if (
            (not pmid and not hit.get("doi") and not hit.get("eprint"))
            or (hit.get("doi") and normalize_doi(hit["doi"]) != doi)
            or (hit.get("eprint") and hit["eprint"] != arxiv)
            or (kinds and _kind(hit) and _kind(hit) not in kinds)
            or _identity(hit) != local
            or _version_conflict(fields, hit)
        ):
            return decision("review", "Competing search results or publication versions")

    reason = "Identifier, title, author and year agree"
    return Decision(
        "confirmed", reason, doi_valid, arxiv_valid, _propose(fields, records, reason, arxiv)
    )
