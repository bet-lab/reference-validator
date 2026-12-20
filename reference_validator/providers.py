"""Provider transports and adapters. Search results are candidates for verification."""

import math
import re
import threading
import time
import xml.etree.ElementTree as ET
from concurrent.futures import CancelledError, ThreadPoolExecutor
from email.utils import parsedate_to_datetime
from typing import Dict, Optional
from urllib.parse import quote

import requests

from .matching import (
    ARXIV,
    REGISTRIES,
    Evidence,
    discover,
    identifier_issue,
    identifiers,
    normalize_doi,
    valid_doi,
)

SOURCES = REGISTRIES + ("arxiv", "pubmed", "dblp", "semantic_scholar", "openalex")
SEARCH_LIMIT = 5
ATTEMPTS = 3


def _first(value):
    if isinstance(value, list):
        return value[0] if value else None
    return value


def _names(authors):
    if isinstance(authors, str):
        return authors
    result = []
    for item in authors or []:
        if isinstance(item, str):
            name = item
        else:
            name = item.get("name") or item.get("text")
            if not name and item.get("family"):
                name = ", ".join(filter(None, [item["family"], item.get("given")]))
        if not name:
            return ""
        result.append(name.strip())
    return " and ".join(result)


def _normalize(source, raw):
    """Accept the historical raw Crossref and provider method return shapes."""
    if not isinstance(raw, dict):
        raise TypeError("Unexpected metadata record")
    data = {k.lower(): v for k, v in raw.items() if isinstance(v, (str, int))}
    data["title"] = _first(raw.get("title"))
    data["author"] = _names(raw.get("author") or raw.get("authors"))
    if source == "crossref":
        if raw.get("container-title"):
            field = (
                "booktitle"
                if raw.get("type") in ("proceedings-article", "book-chapter")
                else "journal"
            )
            data[field] = _first(raw["container-title"])
        for key in ("published-print", "published", "issued", "published-online"):
            dates = _first((raw.get(key) or {}).get("date-parts"))
            if dates:
                data["year"] = dates[0]
                break
        for key, field in (
            ("issue", "number"),
            ("page", "pages"),
            ("ISSN", "issn"),
            ("ISBN", "isbn"),
            ("edition-number", "edition"),
        ):
            if key in raw:
                data[field] = _first(raw[key])
        if raw.get("subtitle"):
            data["title"] = f"{data['title']}: {_first(raw['subtitle'])}"
    if source == "arxiv":
        # arXiv's doi and journal_ref point to the later published version.
        data.pop("doi", None)
        data.pop("journal", None)
    if raw.get("arxiv_id") or raw.get("arxivid"):
        data["eprint"] = raw.get("arxiv_id") or raw.get("arxivid")
        data["eprinttype"] = "arxiv"
    if data.get("doi"):
        data["doi"] = normalize_doi(data["doi"])
    if data.get("pages"):
        data["pages"] = re.sub(r"(?<=\d)[-–](?=\d)", "--", str(data["pages"]))
    fields = (
        "title",
        "author",
        "year",
        "journal",
        "booktitle",
        "publisher",
        "volume",
        "number",
        "pages",
        "issn",
        "isbn",
        "doi",
        "url",
        "type",
        "edition",
        "version",
        "eprint",
        "eprinttype",
        "pmid",
    )
    result = {key: str(data[key]).strip() for key in fields if data.get(key)}
    if not result:
        raise ValueError("Empty metadata record")
    return result


def _ranked(records):
    if not records:
        return None
    return dict(records[0], _alternatives=records[1:]) if len(records) > 1 else records[0]


def _outcome(source, method, identifier, fetch):
    try:
        raw = fetch()
        if isinstance(raw, Evidence):
            return raw
        if raw is None:
            return Evidence("absent", method=method, identifier=identifier)
        data = _normalize(source, raw)
        alternatives = [_normalize(source, hit) for hit in raw.get("_alternatives", [])]
        return Evidence(
            "found", data, method=method, identifier=identifier, alternatives=alternatives
        )
    except Exception as exc:
        # Keep provider faults visible without dropping other evidence for this entry.
        return Evidence(
            "failed", reason=f"{type(exc).__name__}: {exc}", method=method, identifier=identifier
        )


def _retry_delay(header, attempt):
    if header:
        try:
            return max(0, int(header))
        except ValueError:
            try:
                return max(0, parsedate_to_datetime(header).timestamp() - time.time())
            except (TypeError, ValueError, OverflowError):
                pass
    return 2**attempt


class ProviderMixin:
    """One request at a time per provider, shared by all workers of this validator."""

    def _init_providers(self, delay, clock=None, sleep=None):
        """Set per-provider request limits shared by all entries of one validator."""
        if not math.isfinite(delay) or delay < 0:
            raise ValueError("delay must be finite and nonnegative")
        self.delay = delay
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._provider_stop: Optional[threading.Event] = None
        self._locks = {name: threading.Lock() for name in SOURCES}
        self._next_request = {name: 0.0 for name in SOURCES}

    def _request(self, source, url, params=None):
        """Respect cooldowns and stop before another request when the review closes."""
        interval = max(self.delay, 5.0) if source == "arxiv" else self.delay
        stop = self._provider_stop
        with self._locks[source]:
            for attempt in range(ATTEMPTS):
                wait = self._next_request[source] - self._clock()
                if wait > max(interval, 60):
                    raise requests.HTTPError("Provider requested an extended retry delay")
                if stop is not None:
                    if stop.wait(max(0, wait)):
                        raise CancelledError()
                elif wait > 0:
                    self._sleep(wait)
                self._next_request[source] = self._clock() + interval
                retry_after = None
                try:
                    response = requests.get(url, params=params, timeout=10)
                except (requests.Timeout, requests.ConnectionError):
                    if attempt == ATTEMPTS - 1:
                        raise
                else:
                    status = response.status_code
                    if status == 200:
                        return response
                    if status == 404:
                        return None
                    if status not in (408, 429, 500, 502, 503, 504):
                        raise requests.HTTPError(f"HTTP {status}")
                    retry_after = response.headers.get("Retry-After")
                self._next_request[source] = max(
                    self._next_request[source], self._clock() + _retry_delay(retry_after, attempt)
                )
            raise requests.HTTPError(f"HTTP {status} after {ATTEMPTS} attempts")

    def fetch_crossref_data(self, doi: str) -> Optional[Dict]:
        """Look up a DOI and preserve Crossref's raw message format."""
        url = "https://api.crossref.org/works/" + quote(normalize_doi(doi))
        response = self._request("crossref", url)
        return response.json()["message"] if response is not None else None

    def fetch_datacite_data(self, doi: str) -> Optional[Dict]:
        """Look up a DataCite record, preserving the publisher's role."""
        response = self._request(
            "datacite", "https://api.datacite.org/dois/" + quote(normalize_doi(doi))
        )
        if response is None:
            return None
        record = response.json()["data"]
        data = record["attributes"]
        return {
            "title": (_first(data.get("titles")) or {}).get("title"),
            "authors": [a.get("name") for a in data.get("creators", [])],
            "year": data.get("publicationYear"),
            "publisher": data.get("publisher"),
            "doi": data.get("doi") or record.get("id"),
            "url": data.get("url"),
            "type": (data.get("types") or {}).get("resourceTypeGeneral"),
            "version": data.get("version"),
        }

    def fetch_zenodo_data(self, doi: str) -> Optional[Dict]:
        """Look up a Zenodo record by its record number."""
        match = re.fullmatch(r"10\.5281/zenodo\.(\d+)", normalize_doi(doi))
        if not match:
            return None
        response = self._request("zenodo", "https://zenodo.org/api/records/" + match[1])
        if response is None:
            return None
        record = response.json()
        data = record["metadata"]
        return {
            "title": data["title"],
            "authors": [a.get("name") for a in data.get("creators", [])],
            "year": (data.get("publication_date") or "")[:4],
            "doi": data.get("doi") or record.get("doi"),
            "publisher": data.get("publisher") or "Zenodo",
            "version": data.get("version"),
            "url": (record.get("links") or {}).get("html"),
        }

    def fetch_arxiv_data(self, arxiv_id: str) -> Optional[Dict]:
        """Look up one arXiv version. Related journal metadata stays separate."""
        response = self._request(
            "arxiv", "https://export.arxiv.org/api/query", {"id_list": arxiv_id}
        )
        if response is None:
            return None
        root = ET.fromstring(response.content)
        atom = "{http://www.w3.org/2005/Atom}"
        if root.tag != atom + "feed":
            raise ValueError("Unexpected arXiv response")
        entry = root.find(atom + "entry")
        if entry is None:
            return None
        match = re.search(r"arxiv\.org/abs/(" + ARXIV + r")$", entry.findtext(atom + "id", ""))
        if not match:
            raise ValueError("Missing arXiv identifier")
        return {
            "arxiv_id": match[1],
            "title": " ".join(entry.findtext(atom + "title", "").split()),
            "authors": [a.text for a in entry.findall(atom + "author/" + atom + "name")],
            "year": entry.findtext(atom + "published", "")[:4],
            "journal": entry.findtext("{http://arxiv.org/schemas/atom}journal_ref"),
            "doi": entry.findtext("{http://arxiv.org/schemas/atom}doi"),
        }

    def fetch_pubmed_data(self, pmid: str) -> Optional[Dict]:
        """Look up the article and the identifiers returned by PubMed."""
        response = self._request(
            "pubmed",
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
            {"db": "pubmed", "id": pmid, "retmode": "xml"},
        )
        if response is None:
            return None
        root = ET.fromstring(response.content)
        if root.tag != "PubmedArticleSet" or root.find(".//ERROR") is not None:
            raise ValueError("Unexpected PubMed response")
        article = root.find("PubmedArticle")
        if article is None:
            return None
        authors = []
        for author in article.findall(".//Author"):
            authors.append(
                author.findtext("CollectiveName")
                or ", ".join(
                    filter(None, [author.findtext("LastName"), author.findtext("ForeName")])
                )
            )
        title = article.find(".//ArticleTitle")
        return {
            "pmid": article.findtext(".//PMID"),
            "doi": article.findtext(".//ArticleId[@IdType='doi']"),
            "title": "".join(title.itertext()) if title is not None else "",
            "authors": authors,
            "year": article.findtext(".//PubDate/Year"),
            "journal": article.findtext(".//Journal/Title"),
        }

    def fetch_dblp_data(self, title: str, author: Optional[str] = None) -> Optional[Dict]:
        """Search DBLP, retaining alternate hits for ambiguity checks."""
        response = self._request(
            "dblp",
            "https://dblp.org/search/publ/api",
            {
                "q": f"{title} {author}" if author else title,
                "h": SEARCH_LIMIT,
                "format": "json",
            },
        )
        if response is None:
            return None
        group = response.json()["result"]["hits"]
        if str(group.get("@total")) == "0":
            return None
        records = []
        for hit in group["hit"]:
            data = hit["info"]
            authors = (data.get("authors") or {}).get("author", [])
            if not isinstance(authors, list):
                authors = [authors]
            records.append(
                {
                    "title": data.get("title"),
                    "year": data.get("year"),
                    "doi": data.get("doi"),
                    "authors": [a.get("text") if isinstance(a, dict) else a for a in authors],
                    "journal": data.get("venue"),
                    "type": data.get("type"),
                }
            )
        return _ranked(records)

    def fetch_semantic_scholar_data(
        self, title: str, author: Optional[str] = None
    ) -> Optional[Dict]:
        """Search Semantic Scholar for title candidates with external identifiers."""
        response = self._request(
            "semantic_scholar",
            "https://api.semanticscholar.org/graph/v1/paper/search",
            {
                "query": f"{title} {author}" if author else title,
                "limit": SEARCH_LIMIT,
                "fields": "title,authors,year,venue,externalIds",
            },
        )
        if response is None:
            return None
        payload = response.json()
        if payload.get("total") == 0:
            return None
        records = []
        for paper in payload["data"]:
            ids = paper.get("externalIds") or {}
            records.append(
                {
                    "title": paper.get("title"),
                    "authors": [a.get("name") for a in paper.get("authors", [])],
                    "year": paper.get("year"),
                    "journal": paper.get("venue"),
                    "doi": ids.get("DOI") or paper.get("doi"),
                    "arxiv_id": ids.get("ArXiv"),
                }
            )
        return _ranked(records)

    def fetch_openalex_data(
        self, doi: Optional[str] = None, title: Optional[str] = None
    ) -> Optional[Dict]:
        """Retrieve an OpenAlex DOI record or search by title."""
        url = "https://api.openalex.org/works"
        if doi:
            response = self._request("openalex", url + "/doi:" + quote(normalize_doi(doi)))
        elif title:
            response = self._request(
                "openalex", url, {"filter": f"title.search:{title}", "per-page": SEARCH_LIMIT}
            )
        else:
            return None
        if response is None:
            return None
        payload = response.json()
        records = []
        for data in [payload] if doi else payload["results"]:
            venue = (data.get("primary_location") or {}).get("source") or {}
            biblio = data.get("biblio") or {}
            pages = biblio.get("first_page")
            if pages and biblio.get("last_page"):
                pages = f"{pages}--{biblio['last_page']}"
            records.append(
                {
                    "title": data.get("title"),
                    "year": data.get("publication_year"),
                    "authors": [
                        (a.get("author") or {}).get("display_name")
                        for a in data.get("authorships", [])
                    ],
                    "journal": venue.get("display_name"),
                    "doi": normalize_doi(data.get("doi") or ""),
                    "volume": biblio.get("volume"),
                    "number": biblio.get("issue"),
                    "pages": pages,
                    "type": data.get("type"),
                }
            )
        return _ranked(records)

    def _call(self, source, method, identifier, *args):
        fetch = getattr(self, f"fetch_{source}_data")
        return _outcome(source, method, identifier, lambda: fetch(*args))

    def _fetch_concurrently(self, doi, arxiv_id, title, author):
        jobs = {}
        if doi and valid_doi(doi):
            jobs["crossref"] = jobs["datacite"] = ("doi", doi, doi)
            if doi.startswith("10.5281/zenodo."):
                jobs["zenodo"] = ("doi", doi, doi)
        if arxiv_id:
            jobs["arxiv"] = ("arxiv", arxiv_id, arxiv_id)
        if not (doi or arxiv_id) and title:
            jobs["dblp"] = jobs["semantic_scholar"] = ("title", title, title, author)
            jobs["openalex"] = ("title", title, None, title)
        if not jobs:
            return {}
        with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
            futures = {name: pool.submit(self._call, name, *args) for name, args in jobs.items()}
            results = {name: future.result() for name, future in futures.items()}
        return results

    def _collect(self, results, doi, arxiv, title="", author=""):
        hits = self._fetch_concurrently(doi, arxiv, title, author)
        for source, raw in hits.items():
            if isinstance(raw, Evidence):
                results[source] = raw
                continue
            # Legacy callers stub the concurrent hook with raw provider responses.
            method, target = "title", title
            if source in REGISTRIES or (source == "openalex" and doi):
                method, target = "doi", doi
            elif source == "arxiv":
                method, target = "arxiv", arxiv
            results[source] = _outcome(source, method, target, lambda record=raw: record)

    def lookup(self, fields: dict, offline: bool = False) -> Dict[str, Evidence]:
        """Collect outcomes in a fixed order. Never contact providers in offline mode."""
        reason = "Offline" if offline else "Not applicable"
        results = {name: Evidence("skipped", reason=reason) for name in SOURCES}
        if offline:
            return results
        groups = identifiers(fields)
        issue = identifier_issue(fields, groups)
        if issue:
            return {name: Evidence("skipped", reason=issue) for name in SOURCES}
        doi, arxiv, pmid = (next(iter(group), "") for group in groups)
        title = "" if pmid else fields.get("title", "")
        self._collect(results, doi, arxiv, title, fields.get("author", ""))
        if (
            doi
            and results["crossref"].status != "skipped"
            and results["openalex"].status == "skipped"
            and not any(results[name].status == "found" for name in REGISTRIES)
        ):
            results["openalex"] = self._call("openalex", "doi", doi, doi)
        if pmid:
            results["pubmed"] = self._call("pubmed", "pmid", pmid, pmid)
        if not (doi or arxiv):
            candidate, preprint = discover(fields, results)
            if candidate or preprint:
                self._collect(results, candidate, preprint)
        return results
