"""Publication identity checks and local parsing regressions with stubbed providers."""

import unittest
from itertools import product
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from reference_validator.matching import Evidence, assess, discover, identifiers
from reference_validator.validator import BibTeXValidator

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

    def test_inherited_fields_cannot_be_shadowed_by_provider_values(self):
        for link in ("crossref", "xdata"):
            with self.subTest(link=link):
                local = dict(LOCAL, **{link: "meta"})
                result = assess(local, {"crossref": record(dict(RESULT, volume="42"))})
                self.assertTrue(result.doi_valid)
                self.assertEqual(result.status, "review")
                self.assertIn(link, result.reason)
                self.assertFalse(result.proposals)
                self.assertEqual(assess(local, {"crossref": Evidence("skipped")}).status, "review")

    def test_tex_title_grouping_case_and_commands_have_to_agree(self):
        for title, other in [
            ("On $a^{b}c$", "On $a^{bc}$"),
            ("On $a$", "On $A$"),
            (r"On \(a_{bc}\)", r"On \(a_{b}c\)"),
            (r"On \Gamma", r"On \gamma"),
            (r"On \textbf{a}b", r"On \textbf{ab}"),
        ]:
            with self.subTest(title=title, other=other):
                local = dict(IDENTITY, title=title)
                hit = dict(RESULT, title=other)
                self.assertEqual(discover(local, {"dblp": record(hit, "title", title)}), ("", ""))
                supplied = dict(local, doi=DOI)
                self.assert_blocked(assess(supplied, {"crossref": record(hit)}))
                exact = assess(supplied, {"crossref": record(dict(RESULT, title=title))})
                self.assertEqual(exact.status, "confirmed")

    def test_journal_arxiv_id_and_version_take_precedence_over_search(self):
        requested = "2501.11111v1"
        for field in ("journal", "journaltitle"):
            with self.subTest(field=field):
                local = dict(IDENTITY, **{field: f"arXiv preprint arXiv:{requested}"})
                self.assertEqual(identifiers(local)[1], {requested})
                for other in ("2501.22222", "2501.11111"):
                    hit = dict(IDENTITY, eprint=other, eprinttype="arxiv")
                    returned = dict(hit, eprint=other + "v2")
                    self.assert_blocked(
                        assess(
                            local,
                            {
                                "semantic_scholar": record(hit, "title", local["title"]),
                                "arxiv": record(returned, "arxiv", other),
                            },
                        )
                    )
                    self.assert_blocked(
                        assess(local, {"arxiv": record(returned, "arxiv", requested)})
                    )
                exact = dict(IDENTITY, eprint=requested, eprinttype="arxiv")
                result = assess(local, {"arxiv": record(exact, "arxiv", requested)})
                self.assertTrue(result.arxiv_valid)
                self.assertIn(("eprint", requested), [(p.field, p.value) for p in result.proposals])
                self.assert_blocked(assess(dict(local, eprint="2501.11111v2"), {}))

    def test_arxiv_prefix_spacing_preserves_the_version_in_local_fields(self):
        prefixes = (
            "arXiv:~",
            "arXiv~:~",
            "arXiv preprint arXiv:~",
            "arXiv e-prints, ",
            r"{arXiv}:\,",
            r"arXiv:\ ",
            r"arXiv:\quad ",
            r"arXiv:\nobreakspace{}",
        )
        requested = "2501.11111v1"
        other = dict(IDENTITY, eprint="2501.22222", eprinttype="arxiv")
        for field, prefix in product(("journal", "journaltitle", "note"), prefixes):
            with self.subTest(field=field, prefix=prefix):
                local = dict(IDENTITY, **{field: prefix + requested})
                self.assertEqual(identifiers(local)[1], {requested})
                self.assert_blocked(
                    assess(
                        local,
                        {
                            "semantic_scholar": record(other, "title", local["title"]),
                            "arxiv": record(other, "arxiv", other["eprint"]),
                        },
                    )
                )
                correct = dict(other, eprint=requested)
                self.assertEqual(
                    assess(local, {"arxiv": record(correct, "arxiv", requested)}).status,
                    "confirmed",
                )

    def test_uncertain_arxiv_text_prevents_search_based_assignment(self):
        forms = (
            "arXiv hep-th/9900001",
            "arXiv:2501.11111v1, 2501.22222v2",
            "arXiv:2501.11111v1, grant No. 2025.12345, 2501.22222v2",
            r"arXiv:\unknown{2501.11111v1}",
            "arXiv preprint (2501.11111v1)",
            "arXiv:hep-th/9900001",
            "arXiv:2501.11111~v1",
            "arXiv:2501.11111v?",
            "arXiv:2501.22222 and arXiv:~2501.11111v?",
        )
        other = dict(IDENTITY, eprint="2501.22222", eprinttype="arxiv")
        for field, form in product(("journal", "journaltitle", "note"), forms):
            with self.subTest(field=field, form=form):
                local = dict(IDENTITY, **{field: form})
                result = assess(
                    local,
                    {
                        "semantic_scholar": record(other, "title", local["title"]),
                        "arxiv": record(other, "arxiv", other["eprint"]),
                    },
                )
                self.assertEqual(result.status, "review")
                self.assertIn("arXiv", result.reason)
                self.assertFalse(result.proposals)

    def test_parsed_arxiv_references_constrain_provider_requests(self):
        wanted = "2501.11111v1"
        other = "2501.22222v2"
        cases = [
            (r"\texttt{arXiv:2501.11111v1}", wanted),
            (r"\url{https://arxiv.org/abs/2501.11111v1}", wanted),
            ("arXiv hep-th/9900001", None),
            ("arXiv:2501.11111v1, 2501.22222v2", None),
        ]
        with TemporaryDirectory() as directory:
            path = Path(directory) / "paper.bib"
            for (note, expected), returned in product(cases, (wanted, other)):
                with self.subTest(note=note, returned=returned):
                    source = (
                        "@misc{x,title={A study of DNA},author={Jane Lee},year={2025},note={"
                        + note
                        + "}}"
                    )
                    path.write_text(source, encoding="utf-8")
                    validator = BibTeXValidator(str(path))
                    response = dict(IDENTITY, eprint=returned, eprinttype="arxiv")
                    with patch.object(
                        validator, "_fetch_concurrently", return_value={"arxiv": response}
                    ) as fetch:
                        (result,) = validator.validate_all(show_progress=False)
                    if expected:
                        fetch.assert_called_once()
                        self.assertEqual(fetch.call_args.args[1], expected)
                    else:
                        fetch.assert_not_called()
                    validator.apply_automatic()
                    if expected == returned:
                        self.assertTrue(result.arxiv_valid)
                        self.assertEqual(validator.applied["x"]["eprint"], wanted)
                    else:
                        self.assert_blocked(result.decision)
                        self.assertEqual(path.read_text(encoding="utf-8"), source)

    def test_arxiv_reference_ends_before_fragments_and_unrelated_numbers(self):
        requested = "2501.11111v1"
        correct = dict(IDENTITY, eprint=requested, eprinttype="arxiv")
        wrong = dict(correct, eprint="2501.22222v2")
        for field, text in [
            ("url", r"https://arxiv.org/abs/2501.11111v1\#section"),
            ("url", "https://arxiv.org/abs/2501.11111v1#section"),
            ("url", r"https://arxiv.org/pdf/2501.11111v1.pdf\#page=2"),
            ("eprint", "{2501.11111v1}"),
            ("note", "arXiv:2501.11111v1, grant 123456"),
            ("note", "arXiv:2501.11111v1, grant 2025.12345"),
            ("note", "arXiv:2501.11111v1, grant No. 2025.12345"),
            ("note", "arXiv:2501.11111v1, grant 2025.123456"),
            ("note", "Grant number 2025.123456, arXiv:2501.11111v1"),
        ]:
            with self.subTest(field=field, text=text):
                local = dict(IDENTITY, **{field: text})
                self.assertEqual(identifiers(local)[1], {requested})
                match = assess(local, {"arxiv": record(correct, "arxiv", requested)})
                self.assertEqual(match.status, "confirmed")
                self.assert_blocked(
                    assess(
                        local,
                        {
                            "semantic_scholar": record(wrong, "title", local["title"]),
                            "arxiv": record(wrong, "arxiv", wrong["eprint"]),
                        },
                    )
                )

    def test_explicit_malformed_arxiv_links_and_eprints_prevent_discovery(self):
        for field, text in [
            ("url", "https://arxiv.org/abs/2501.11111v?"),
            ("url", r"https://arxiv.org/pdf/2501.11111\unknown.pdf"),
            ("url", "https://arxiv.org/abs/2501.11111v1/other"),
            ("eprint", r"arXiv:\unknown{2501.11111v1}"),
            ("eprint", "2501.11111 v1"),
        ]:
            with self.subTest(field=field, text=text):
                local = dict(IDENTITY, **{field: text})
                decision = assess(local, {})
                self.assertEqual(decision.status, "review")
                self.assertIn("arXiv", decision.reason)

    def test_unrelated_url_and_grant_numbers_do_not_look_like_arxiv_ids(self):
        fields = dict(LOCAL, url="https://example.org/abs/2501.11111", note="Grant 123456")
        self.assertFalse(identifiers(fields)[1])
        self.assertEqual(assess(fields, {"crossref": record()}).status, "confirmed")

    def test_publication_symbols_are_escaped_once_without_changing_evidence(self):
        """Every mixture of raw and escaped symbols converges to one proposal."""
        symbols = "&%#$_"
        escaped = "".join("\\" + symbol for symbol in symbols)
        for prefixes in product(("", "\\"), repeat=len(symbols)):
            text = "".join(prefix + symbol for prefix, symbol in zip(prefixes, symbols))
            with self.subTest(text=text):
                data = dict(RESULT, journal=text, booktitle=text, publisher=text)
                evidence = {
                    "crossref": record(data),
                    "datacite": record(dict(data, journal=escaped)),
                }
                local = dict(LOCAL, volume="7")
                proposals = assess(local, evidence).proposals
                self.assertEqual(
                    [(p.field, p.value, p.automatic) for p in proposals],
                    [(name, escaped, True) for name in ("journal", "booktitle", "publisher")],
                )
                self.assertEqual(data["journal"], text)
                saved = dict(local, **{p.field: p.value for p in proposals})
                self.assertFalse(assess(saved, evidence).proposals)

    def test_verbatim_fields_and_local_journal_keep_their_spelling(self):
        """Only the candidate publication text is encoded for individual review."""
        doi = "10.1234/a_b"
        url = "https://example.org/a_b?q=1&lang=en#part"
        data = dict(RESULT, doi=doi, url=url, journal="A & B")
        local = dict(IDENTITY, journal="A & B", volume="7")
        evidence = {
            "crossref": record(data, identifier=doi),
            "dblp": record(data, "title", "query"),
        }
        self.assertEqual(
            {p.field: p.value for p in assess(local, evidence).proposals}, {"doi": doi, "url": url}
        )
        local.update(doi=doi, url=url, journal=r"{A} \& C")
        (proposal,) = assess(local, evidence).proposals
        self.assertEqual((proposal.original, proposal.value), (r"{A} \& C", r"A \& B"))
        self.assertFalse(proposal.automatic)

    def test_ambiguous_provider_text_cannot_be_inserted_or_imply_consensus(self):
        """Unsafe text disqualifies that field even when a second source offers plain text."""
        for text in (
            r"\emph{A}",
            r"\TeX",
            "A{B}",
            "A~B",
            "A^B",
            "<i>A</i>",
            "A &amp; B",
            "A\nB",
            "$x_i$",
        ):
            with self.subTest(text=text):
                evidence = {
                    "crossref": record(dict(RESULT, journal=text)),
                    "datacite": record(dict(RESULT, journal="A")),
                }
                self.assertEqual([p.field for p in assess(LOCAL, evidence).proposals], ["volume"])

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
