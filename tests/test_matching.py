"""Identity checks are pure and independent of HTTP, storage and worker order."""

import unittest

from reference_validator.matching import Evidence, assess

DOI = "10.1234/test"
IDENTITY = {"title": "A study of {DNA}", "author": "Lee, Jane", "year": "2025"}
LOCAL = dict(IDENTITY, doi=DOI, ENTRYTYPE="article")
RESULT = dict(IDENTITY, doi=DOI, title="A study of DNA", author="Jane Lee", volume="7")


def record(data=RESULT, method="doi", identifier=DOI):
    return Evidence("found", data, method=method, identifier=identifier)


class MatchingTests(unittest.TestCase):
    def assert_blocked(self, result):
        self.assertNotEqual(result.status, "confirmed")
        self.assertFalse(any(p.selectable or p.automatic for p in result.proposals))
        self.assertTrue(result.reason)

    def test_confirmed_fill_and_provenance(self):
        result = assess(LOCAL, {"crossref": record()})
        self.assertEqual(result.status, "confirmed")
        self.assertTrue(result.doi_valid)
        self.assertEqual(len(result.proposals), 1)
        proposal = result.proposals[0]
        self.assertEqual((proposal.field, proposal.original, proposal.value), ("volume", "", "7"))
        self.assertEqual(proposal.source, "crossref")
        self.assertTrue(proposal.reason and proposal.automatic and proposal.selectable)
        self.assertFalse(assess(dict(LOCAL, volume="7"), {"crossref": record()}).proposals)

    def test_existing_conflict_is_individual_only(self):
        result = assess(dict(LOCAL, volume="8"), {"crossref": record()})
        self.assertEqual(result.status, "confirmed")
        (proposal,) = result.proposals
        self.assertTrue(proposal.selectable)
        self.assertFalse(proposal.automatic)
        self.assertEqual((proposal.original, proposal.value), ("8", "7"))

    def test_resolving_the_doi_does_not_confirm_a_different_work(self):
        for conflict in [
            {"title": "A study of RNA"},
            {"author": "Lee, John"},
            {"author": "Lee, Jane and Doe, John"},
            {"year": "1980"},
        ]:
            with self.subTest(conflict=conflict):
                result = assess(LOCAL, {"crossref": record(dict(RESULT, **conflict))})
                self.assertTrue(result.doi_valid)
                self.assertEqual(result.status, "mismatch")
                self.assert_blocked(result)

    def test_incomplete_identity_on_either_side_requires_review(self):
        for key in IDENTITY:
            with self.subTest(key=key):
                self.assert_blocked(assess(dict(LOCAL, **{key: ""}), {"crossref": record()}))
                self.assert_blocked(assess(LOCAL, {"crossref": record(dict(RESULT, **{key: ""}))}))

    def test_origin_and_returned_identifier_must_both_match(self):
        for evidence in [
            record(dict(RESULT, doi="10.1234/other")),
            record(dict(RESULT, doi="")),
            record(identifier="10.1234/other"),
            record(method="title", identifier=IDENTITY["title"]),
        ]:
            with self.subTest(evidence=evidence):
                result = assess(LOCAL, {"crossref": evidence})
                self.assertFalse(result.doi_valid)
                self.assert_blocked(result)

    def test_search_hits_are_only_candidates(self):
        for title in ["An unrelated paper", IDENTITY["title"]]:
            hit = record(dict(RESULT, title=title), "title", IDENTITY["title"])
            result = assess(
                IDENTITY,
                {"dblp": hit, "crossref": Evidence("absent"), "datacite": Evidence("absent")},
            )
            self.assertFalse(result.doi_valid)
            self.assert_blocked(result)

    def test_discovered_doi_needs_independent_confirmation(self):
        hit = record(RESULT, "title", IDENTITY["title"])
        result = assess(IDENTITY, {"dblp": hit, "crossref": record()})
        self.assertEqual(result.status, "confirmed")
        self.assertEqual({p.field for p in result.proposals if p.automatic}, {"volume", "doi"})
        result = assess(IDENTITY, {"dblp": hit, "crossref": record(dict(RESULT, year="1980"))})
        self.assert_blocked(result)

    def test_competing_versions_regardless_of_response_order(self):
        conflicting = record(dict(RESULT, doi="10.1234/version2"), "title", IDENTITY["title"])
        evidence = {"crossref": record(), "dblp": conflicting}
        result = assess(LOCAL, evidence)
        self.assert_blocked(result)
        self.assertEqual(result, assess(LOCAL, dict(reversed(list(evidence.items())))))

    def test_conflicting_metadata_on_one_work_is_selectable_by_source(self):
        evidence = {"datacite": record(dict(RESULT, volume="12")), "crossref": record()}
        decision = assess(LOCAL, evidence)
        self.assertEqual(decision.status, "confirmed")
        self.assertEqual(
            [(p.source, p.value) for p in decision.proposals],
            [("crossref", "7"), ("datacite", "12")],
        )
        self.assertTrue(all(p.selectable and not p.automatic for p in decision.proposals))
        decision = assess(dict(LOCAL, volume="7"), evidence)
        (proposal,) = decision.proposals
        self.assertEqual(proposal.source, "datacite")
        self.assertTrue(proposal.selectable and not proposal.automatic)

    def test_conflicting_editions_and_publication_types(self):
        for changes in [
            {"edition": "2"},
            {"type": "posted-content"},
            {"type": "proceedings-article"},
            {"type": "Dataset"},
            {"url": "https://doi.org/10.1234/other"},
            {"url": "https://arxiv.org/abs/2512.0001"},
        ]:
            with self.subTest(changes=changes):
                self.assert_blocked(
                    assess(dict(LOCAL, edition="1"), {"crossref": record(dict(RESULT, **changes))})
                )

    def test_distinct_versions_across_providers_are_not_selectable(self):
        fields = dict(LOCAL, ENTRYTYPE="misc")
        for first, second in [
            ({"edition": "1"}, {"edition": "2"}),
            ({"type": "posted-content"}, {"type": "journal-article"}),
            ({"version": "1"}, {"version": "2"}),
        ]:
            with self.subTest(first=first, second=second):
                self.assert_blocked(
                    assess(
                        fields,
                        {
                            "crossref": record(dict(RESULT, **first)),
                            "datacite": record(dict(RESULT, **second)),
                        },
                    )
                )

    def test_cannot_assign_discovered_doi_to_different_venue_or_edition(self):
        for local in [dict(IDENTITY, journal="A"), dict(IDENTITY, edition="1")]:
            data = dict(RESULT, journal="B", edition="2")
            self.assert_blocked(
                assess(
                    local,
                    {
                        "crossref": record(data),
                        "dblp": record(data, "title", IDENTITY["title"]),
                    },
                )
            )

    def test_unidentified_same_title_alternative_prevents_automatic_assignment(self):
        hit = record(RESULT, "title", IDENTITY["title"])
        hit.alternatives.append(IDENTITY)
        self.assert_blocked(assess(IDENTITY, {"dblp": hit, "crossref": record()}))

    def test_different_search_hit_cannot_supply_fields(self):
        unrelated = record(dict(RESULT, title="Something else", journal="Wrong"), "title", "query")
        result = assess(LOCAL, {"crossref": record(), "dblp": unrelated})
        self.assertFalse(any(p.field == "journal" for p in result.proposals))

    def test_preprint_and_publication_remain_separate(self):
        preprint = dict(IDENTITY, eprint="2412.12345", eprinttype="arxiv")
        arxiv = record(dict(preprint, doi=DOI, journal="Journal"), "arxiv", preprint["eprint"])
        result = assess(preprint, {"arxiv": arxiv})
        self.assertTrue(result.arxiv_valid)
        self.assertFalse(result.doi_valid)
        self.assertFalse(any(p.field in ("doi", "journal") for p in result.proposals))
        self.assert_blocked(assess(dict(preprint, doi=DOI), {"arxiv": arxiv, "crossref": record()}))
        self.assert_blocked(assess(dict(preprint, eprint="2412.12345v2"), {"arxiv": arxiv}))

    def test_unversioned_preprint_stays_unversioned_on_repeated_checks(self):
        local = dict(IDENTITY, note="arXiv:2412.12345")
        data = dict(IDENTITY, eprint="2412.12345v2", eprinttype="arxiv")
        evidence = {"arxiv": record(data, "arxiv", "2412.12345")}
        decision = assess(local, evidence)
        saved = dict(local, **{p.field: p.value for p in decision.proposals if p.automatic})
        self.assertEqual(saved["eprint"], "2412.12345")
        self.assertEqual(assess(saved, evidence).status, "confirmed")
        self.assertFalse(assess(saved, evidence).proposals)

    def test_not_found_failed_and_offline_are_distinct(self):
        failed = assess(LOCAL, {"crossref": Evidence("failed", reason="timeout")})
        missing = assess(LOCAL, {"crossref": Evidence("absent")})
        self.assert_blocked(failed)
        self.assert_blocked(missing)
        self.assertIn("fail", failed.reason.lower())
        self.assertNotEqual(failed.reason, missing.reason)
        self.assertEqual(assess(LOCAL, {"crossref": Evidence("skipped")}).status, "skipped")
