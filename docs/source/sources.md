(sources)=

# Supported Data Sources

Online validation sends identifiers or search terms derived from the bibliography to the providers below. Search queries can include the title and authors. Use `--offline` for local checks without provider requests.

::::{grid} 1
:gutter: 3

:::{grid-item-card} Crossref
:link: https://www.crossref.org/

Looks up DOIs and supplies publication metadata such as title, authors, publication year, venue, volume, issue, and pages.
:::

:::{grid-item-card} arXiv
:link: https://arxiv.org/

Looks up modern arXiv identifiers found in fields such as `eprint`, `url`, `note`, or an arXiv DOI. Explicit version suffixes such as `v2` are checked. Metadata for the later published article is kept separate from the preprint.
:::

:::{grid-item-card} Semantic Scholar
:link: https://www.semanticscholar.org/

Searches by title and, when available, authors to find candidate DOIs or arXiv identifiers.
:::

:::{grid-item-card} DBLP
:link: https://dblp.org/

Searches computer science publications by title and, when available, authors. Returned identifiers can be looked up separately.
:::

:::{grid-item-card} PubMed
:link: https://pubmed.ncbi.nlm.nih.gov/

Looks up the PMID supplied in `pmid` or `pubmed` and checks the returned identifier.
:::

:::{grid-item-card} OpenAlex
:link: https://openalex.org/

Searches by title or looks up a DOI when the DOI registries return no record. OpenAlex can supply evidence for review but does not independently confirm a DOI for editing.
:::

:::{grid-item-card} Zenodo
:link: https://zenodo.org/

Looks up Zenodo record DOIs of the form `10.5281/zenodo.NUMBER`.
:::

:::{grid-item-card} DataCite
:link: https://datacite.org/

Looks up DOIs alongside Crossref and can corroborate records held in repositories.
:::

::::

## Lookup Outcomes

| Status | Meaning |
| --- | --- |
| `found` | The provider returned a record or candidate. Check the match decision before using it. |
| `absent` | The provider returned no matching record. |
| `failed` | The request or response could not be completed, for example because of a timeout or malformed response. |
| `skipped` | The lookup was inapplicable or intentionally omitted, including in offline mode. |

There is one in-flight request per provider per validation run. Requests to a provider observe the configured `--delay` interval, with a minimum of five seconds for arXiv. Each request has a 10-second connect timeout and a 10-second read timeout. The validator retries timeouts, connection errors, and HTTP 408, 429, 500, 502, 503, and 504 responses, up to three total attempts, and respects `Retry-After` values given in seconds or as a date. If a provider asks for a wait longer than 60 seconds, or longer than the `--delay` interval when that is longer, the lookup is reported as `failed`.

The validator draws proposals from independently matched identifier records. Competing candidates or conflicting records can require review instead of an automatic change. See the [validation logic](logic.md).
