"""Provider protocol fixtures. No test sends metadata off the machine."""

import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch

import requests

from reference_validator.matching import assess
from reference_validator.providers import ProviderMixin

DOI = "10.1234/example"
FIELDS = {"title": "A long enough paper title", "author": "Lee, Jane", "year": "2025"}
CROSSREF = {
    "DOI": DOI.upper(),
    "author": [{"given": "Jane", "family": "Lee"}],
    "title": [FIELDS["title"]],
    "issued": {"date-parts": [[2025, 2]]},
    "container-title": ["Journal"],
    "type": "journal-article",
    "issue": "3",
    "page": "1-7",
    "ISSN": ["0011-2233"],
}


def response(status=200, payload=None, headers=None, content=b""):
    result = Mock(status_code=status, headers=headers or {}, content=content)
    result.json.return_value = payload
    return result


class Clock:
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, duration):
        self.now += duration


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.client = ProviderMixin()
        self.client._init_providers(0, self.clock.monotonic, self.clock.sleep)
        patcher = patch("reference_validator.providers.requests.get", side_effect=AssertionError)
        self.addCleanup(patcher.stop)
        self.get = patcher.start()

    def test_offline_skips_every_provider_and_search(self):
        with patch.object(self.client, "_fetch_concurrently") as calls:
            outcomes = self.client.lookup(
                dict(FIELDS, doi=DOI, eprint="2512.0012", pmid="11"), offline=True
            )
        self.assertEqual(len(outcomes), 8)
        self.assertTrue(all(e.status == "skipped" for e in outcomes.values()))
        calls.assert_not_called()
        self.get.assert_not_called()

    def test_identifier_conflicts_and_invalid_dois_are_visible_without_requests(self):
        for offline in (True, False):
            for fields in [
                {"doi": "bad"},
                {"doi": DOI, "url": "https://doi.org/10.1234/other"},
                {"eprint": "2501.1234", "note": "arXiv:2501.1235"},
                {"note": "arXiv:2501.1234 and arXiv:2501.1235"},
                {"eprint": "2501.1234", "doi": DOI},
                {"eprint": "broken", "eprinttype": "arXiv"},
                {"pmid": "123", "pubmed": "456"},
                {"pmid": "N/A"},
            ]:
                with self.subTest(offline=offline, fields=fields):
                    evidence = self.client.lookup(fields, offline=offline)
                    self.assertEqual(assess(fields, evidence).status, "review")
        self.get.assert_not_called()

    def test_verified_doi_maps_registry_fields_and_skips_search(self):
        def serve(url, **kwargs):
            return response(payload={"message": CROSSREF}) if "crossref" in url else response(404)

        self.get.side_effect = serve
        fields = dict(FIELDS, doi="https://doi.org/" + DOI)
        outcomes = self.client.lookup(fields)
        self.assertEqual(self.get.call_count, 2)
        result = outcomes["crossref"]
        self.assertEqual((result.status, result.method, result.identifier), ("found", "doi", DOI))
        self.assertEqual(outcomes["datacite"].status, "absent")
        self.assertEqual(outcomes["dblp"].status, "skipped")
        self.assertEqual(
            result.data,
            dict(
                FIELDS,
                doi=DOI,
                journal="Journal",
                number="3",
                pages="1--7",
                issn="0011-2233",
                type="journal-article",
            ),
        )
        self.assertEqual(assess(fields, outcomes).status, "confirmed")

    def test_raw_concurrent_hook_supports_separate_candidate_verification(self):
        candidate = dict(FIELDS, doi=DOI)
        with patch.object(
            self.client,
            "_fetch_concurrently",
            side_effect=[
                {"semantic_scholar": candidate},
                {"crossref": CROSSREF},
            ],
        ) as hook:
            evidence = self.client.lookup(FIELDS)
        self.assertEqual(hook.call_args.args, (DOI, "", "", ""))
        self.assertEqual(assess(FIELDS, evidence).status, "confirmed")
        self.get.assert_not_called()

    def test_semantic_scholar_discovery_and_independent_resolution(self):
        def serve(url, params=None, **kwargs):
            if "semanticscholar" in url:
                self.assertIn(FIELDS["author"], params["query"])
                return response(
                    payload={
                        "data": [
                            {
                                "title": FIELDS["title"],
                                "year": 2025,
                                "authors": [{"name": "Jane Lee"}],
                                "externalIds": {"DOI": DOI},
                            }
                        ]
                    }
                )
            if "openalex" in url:
                self.assertIn(FIELDS["title"], params["filter"])
                return response(payload={"results": []})
            if "dblp" in url:
                return response(payload={"result": {"hits": {"@total": "0"}}})
            if "crossref" in url:
                self.assertTrue(url.endswith(DOI))
                return response(payload={"message": CROSSREF})
            return response(404)

        self.get.side_effect = serve
        evidence = self.client.lookup(FIELDS)
        self.assertEqual(evidence["semantic_scholar"].data["doi"], DOI)
        self.assertEqual(evidence["openalex"].status, "absent")
        self.assertEqual(evidence["crossref"].identifier, DOI)
        decision = assess(FIELDS, evidence)
        self.assertEqual(decision.status, "confirmed")
        self.assertIn("doi", [p.field for p in decision.proposals if p.automatic])

    def test_ambiguous_search_keeps_both_dois_and_never_auto_fills(self):
        def serve(url, **kwargs):
            if "dblp" in url:
                hits = [
                    {
                        "info": {
                            "title": FIELDS["title"],
                            "year": "2025",
                            "doi": doi,
                            "authors": {"author": {"text": "Jane Lee"}},
                        }
                    }
                    for doi in (DOI, DOI + "2")
                ]
                return response(payload={"result": {"hits": {"hit": hits}}})
            return response(404)

        self.get.side_effect = serve
        evidence = self.client.lookup(FIELDS)
        self.assertEqual(evidence["dblp"].alternatives[0]["doi"], DOI + "2")
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual(assess(FIELDS, evidence).status, "review")

    def test_datacite_and_zenodo_do_not_invent_journals(self):
        doi = "10.5281/zenodo.123"

        def serve(url, **kwargs):
            common = {"creators": [{"name": "Lee, Jane"}], "doi": doi}
            if "datacite" in url:
                return response(
                    payload={
                        "data": {
                            "attributes": dict(
                                common,
                                titles=[{"title": FIELDS["title"]}],
                                publicationYear=2025,
                                publisher="Zenodo",
                            )
                        }
                    }
                )
            if "zenodo.org" in url:
                return response(
                    payload={
                        "metadata": dict(
                            common,
                            title=FIELDS["title"],
                            publication_date="2025-01-01",
                        )
                    }
                )
            return response(404)

        self.get.side_effect = serve
        outcomes = self.client.lookup(dict(FIELDS, doi=doi))
        for source in ("datacite", "zenodo"):
            self.assertEqual(outcomes[source].status, "found")
            self.assertNotIn("journal", outcomes[source].data)
            self.assertEqual(outcomes[source].data["publisher"], "Zenodo")

    def test_arxiv_version_and_related_publication_are_not_swapped(self):
        xml = b"""<feed xmlns="http://www.w3.org/2005/Atom" xmlns:a="http://arxiv.org/schemas/atom">
          <entry><id>http://arxiv.org/abs/2501.12345v2</id><title>A long enough paper title</title>
          <author><name>Jane Lee</name></author><published>2025-01-01</published>
          <a:doi>10.1234/publication</a:doi><a:journal_ref>Journal</a:journal_ref></entry></feed>"""
        self.get.side_effect = [response(content=xml)]
        fields = dict(FIELDS, eprint="2501.12345v2")
        evidence = self.client.lookup(fields)
        self.assertEqual(evidence["arxiv"].data["eprint"], fields["eprint"])
        decision = assess(fields, evidence)
        self.assertEqual(decision.status, "confirmed")
        self.assertEqual([p.field for p in decision.proposals], ["eprinttype"])

    def test_pubmed_verifies_the_requested_identifier(self):
        xml = b"""<PubmedArticleSet><PubmedArticle><MedlineCitation><PMID>123</PMID>
        <Article><ArticleTitle>A long enough paper title</ArticleTitle>
        <AuthorList><Author><LastName>Lee</LastName><ForeName>Jane</ForeName></Author></AuthorList>
        <Journal><Title>Journal</Title><JournalIssue><PubDate><Year>2025</Year></PubDate>
        </JournalIssue></Journal></Article></MedlineCitation></PubmedArticle></PubmedArticleSet>"""
        self.get.side_effect = [response(content=xml)]
        fields = dict(FIELDS, pmid="123")
        evidence = self.client.lookup(fields)
        self.assertEqual(evidence["pubmed"].data["journal"], "Journal")
        self.assertEqual(assess(fields, evidence).status, "confirmed")
        self.assertFalse(assess(dict(fields, pmid="124"), evidence).proposals)

    def test_three_timeouts_do_not_mean_missing_doi(self):
        self.get.side_effect = requests.Timeout("timed out")
        fields = {"doi": DOI}
        evidence = self.client.lookup(fields)
        for source in ("crossref", "datacite", "openalex"):
            self.assertEqual(evidence[source].status, "failed")
            self.assertIn("timeout", evidence[source].reason.lower())
        self.assertEqual(self.get.call_count, 9)
        self.assertIn("fail", assess(fields, evidence).reason.lower())

    def test_error_and_malformed_response_do_not_count_as_absent(self):
        for result in (response(403), response(payload={"unexpected": {}})):
            self.get.side_effect = None
            self.get.return_value = result
            evidence = self.client.lookup({"doi": DOI})
            self.assertEqual(evidence["crossref"].status, "failed")
            self.assertEqual(evidence["datacite"].status, "failed")

    def test_openalex_fallback_uses_doi_endpoint_without_title_search(self):
        def serve(url, **kwargs):
            if "openalex" in url:
                self.assertTrue(url.endswith("/doi:" + DOI))
                return response(
                    payload={
                        "doi": "https://doi.org/" + DOI,
                        "publication_year": 2025,
                        "biblio": {"first_page": "1", "last_page": "5"},
                    }
                )
            return response(404)

        self.get.side_effect = serve
        evidence = self.client.lookup(dict(FIELDS, doi=DOI))
        self.assertEqual(evidence["openalex"].data["pages"], "1--5")
        self.assertFalse(assess(FIELDS, evidence).doi_valid)

    def test_retry_after_and_interval_are_enforced_across_workers(self):
        self.client._init_providers(2, self.clock.monotonic, self.clock.sleep)
        starts = []

        def serve(url, **kwargs):
            starts.append(self.clock.now)
            if len(starts) == 1:
                return response(429, headers={"Retry-After": "7"})
            return response(404)

        self.get.side_effect = serve
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(self.client.fetch_crossref_data, [DOI] * 5))
        self.assertEqual(starts, [0, 7, 9, 11, 13, 15])

    def test_repeated_rate_limits_are_bounded_and_keep_the_cooldown(self):
        self.get.side_effect = [response(429, headers={"Retry-After": "4"})] * 3 + [response(404)]
        with self.assertRaisesRegex(requests.HTTPError, "429"):
            self.client.fetch_crossref_data(DOI)
        self.assertEqual(self.get.call_count, 3)
        self.assertEqual(self.clock.now, 8)
        self.assertIsNone(self.client.fetch_crossref_data(DOI))
        self.assertEqual(self.clock.now, 12)

    def test_long_retry_delay_fails_without_early_retry(self):
        self.get.side_effect = [response(429, headers={"Retry-After": "3600"})]
        for _ in range(2):
            with self.assertRaises(requests.HTTPError):
                self.client.fetch_crossref_data(DOI)
        self.assertEqual(self.get.call_count, 1)
        self.assertEqual(self.clock.now, 0)

    def test_arxiv_minimum_delay_does_not_block_other_sources(self):
        self.get.side_effect = [response(404)] * 3
        self.client.fetch_arxiv_data("2501.0012")
        self.client.fetch_crossref_data(DOI)
        self.assertEqual(self.clock.now, 0)
        self.client.fetch_arxiv_data("2501.0013")
        self.assertEqual(self.clock.now, 5)

    def test_stable_evidence_under_reordered_completion(self):
        def lookup(first):
            done = threading.Event()

            def serve(url, **kwargs):
                if first in url:
                    done.set()
                else:
                    self.assertTrue(done.wait(2))
                return (
                    response(payload={"message": CROSSREF}) if "crossref" in url else response(404)
                )

            self.get.side_effect = serve
            return self.client.lookup(dict(FIELDS, doi=DOI))

        a = lookup("crossref")
        b = lookup("datacite")
        self.assertEqual(a["crossref"].status, "found")
        self.assertEqual(list(a.items()), list(b.items()))
        self.assertEqual(assess(dict(FIELDS, doi=DOI), a), assess(dict(FIELDS, doi=DOI), b))
