"""Exercise the shared review writer, validation retries and CLI manuscript checks."""

import json
import random
import unittest
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from unittest.mock import patch

from fastapi.testclient import TestClient

from reference_validator.cli import main
from reference_validator.matching import Evidence
from reference_validator.source import SourceError
from reference_validator.validator import BibTeXValidator

PAPER = (
    "@article{paper, title={A Paper}, author={Lee, Jane}, year={2025}, "
    "doi={10.1234/paper}, journal={Local}, ids={old, older}}"
)
FILL = {"paper": {"volume": "crossref"}}


def confirmed(entry, offline):
    """Supply a corroborated publication with both a missing field and a conflict."""
    data = {name: entry[name] for name in ("title", "author", "year", "doi")}
    data.update(volume="7", journal="New")
    return {"crossref": Evidence("found", data, method="doi", identifier=data["doi"])}


class ReviewCoreTests(unittest.TestCase):
    """Keep the input and any replacement destination isolated from real manuscripts."""

    def setUp(self):
        """Start each review with an original entry and an absent output."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "input.bib"
        self.output = self.source.with_name("updated.bib")
        self.source.write_text(PAPER, encoding="utf-8")

    def validated(self, output=None, lookup=confirmed):
        """Produce real ordered decisions with provider evidence supplied at the boundary."""
        validator = BibTeXValidator(str(self.source), str(output) if output else None)
        with patch.object(validator, "lookup", side_effect=lookup):
            validator.validate_all(False, max_workers=1)
        return validator

    def test_preview_and_restore_preserve_source_layout_and_match_saved_bytes(self):
        """A preview leaves memory and disk untouched and shows the exact subsequent edit."""
        rng = random.Random(411)
        for _ in range(12):
            separator = rng.choice([" ", "\n  ", "\r\n\t"])
            ending = rng.choice(["", "\r\n", "\n"])
            with self.subTest(separator=separator, ending=ending):
                prefix = "\ufeff% Résumé\r\n" + PAPER.replace(", ", "," + separator, 1)[:-1]
                original = (prefix + "}" + ending).encode()
                updated = (prefix + "," + separator + "volume = {7}}" + ending).encode()
                self.source.write_bytes(original)
                validator = self.validated()
                db = validator.db
                key = validator.review_key()
                diff = validator.preview_changes(FILL)
                self.assertIn("+", diff)
                self.assertIn("volume = {7}", diff)
                self.assertEqual(diff.count("\\ No newline at end of file"), 0 if ending else 2)
                self.assertEqual(self.source.read_bytes(), original)
                self.assertIs(db, validator.db)
                self.assertEqual(validator.applied, {})
                self.assertEqual(validator.review_key(), key)
                validator.apply_changes(FILL)
                self.assertEqual(self.source.read_bytes(), updated)
                self.assertEqual(validator.preview_changes({}), "")
                self.assertNotEqual(validator.review_key(), key)
                self.assertEqual(
                    validator.review_key(), BibTeXValidator(str(self.source)).review_key()
                )
                undo = {"paper": ["volume"]}
                self.assertIn(
                    "-" + updated.decode().splitlines()[-1], validator.preview_changes({}, undo)
                )
                self.assertEqual(self.source.read_bytes(), updated)
                validator.apply_changes({}, undo)
                self.assertEqual(self.source.read_bytes(), original)
                self.assertEqual(validator.review_key(), key)

    def test_new_output_compares_to_input_but_replacement_shows_removed_destination(self):
        """Render a real unified diff including missing newline markers and prior output."""
        validator = self.validated(self.output)
        before = validator.review_key()
        diff = validator.preview_changes(FILL)
        self.assertFalse(self.output.exists())
        candidate = PAPER[:-1] + ", volume = {7}}"
        self.assertEqual(
            diff,
            "--- input.bib\n+++ updated.bib\n@@ -1 +1 @@\n"
            f"-{PAPER}\n\\ No newline at end of file\n"
            f"+{candidate}\n\\ No newline at end of file\n",
        )
        self.output.write_bytes(b"Old content\n")
        with self.assertRaises(SourceError):
            validator.preview_changes(FILL)
        validator = self.validated(self.output)
        self.assertNotEqual(validator.review_key(), before)
        self.assertEqual(
            validator.preview_changes(FILL),
            "--- updated.bib\n+++ updated.bib\n@@ -1 +1 @@\n"
            f"-Old content\n+{candidate}\n\\ No newline at end of file\n",
        )
        self.assertEqual(self.output.read_bytes(), b"Old content\n")
        validator.apply_changes(FILL)
        self.assertEqual(self.output.read_bytes(), candidate.encode())
        self.assertEqual(validator.review_key(), self.validated(self.output).review_key())
        self.assertEqual(self.source.read_bytes(), PAPER.encode())

    def test_key_binds_both_paths_file_contents_and_mode_even_for_empty_output(self):
        """Reopening an equivalent review preserves its key, while another scope isolates it."""
        alias = self.source.parent / ".." / self.source.parent.name / self.source.name
        original = BibTeXValidator(str(self.source))
        self.assertEqual(original.review_key(), BibTeXValidator(str(alias)).review_key())
        self.assertNotIn(self.source.name, original.review_key())
        self.output.write_bytes(self.source.read_bytes())
        keys = [
            original.review_key(),
            BibTeXValidator(str(self.source), offline=True).review_key(),
            BibTeXValidator(str(self.output)).review_key(),
        ]
        for content in (None, b"", b"one", b"two"):
            output = self.output.with_name("other.bib")
            if content is not None:
                output.write_bytes(content)
            keys.append(BibTeXValidator(str(self.source), str(output)).review_key())
        self.source.write_bytes(b"% note\n" + PAPER.encode())
        keys.append(BibTeXValidator(str(self.source), str(output)).review_key())
        self.assertEqual(len(set(keys)), len(keys))

    def test_non_utf8_destination_requires_a_different_output_for_preview(self):
        """Refuse to invent a text diff that could conceal loss of binary data."""
        self.output.write_bytes(b"\xff\xfe")
        validator = self.validated(self.output)
        with self.assertRaisesRegex(SourceError, "updated.bib.*UTF-8.*--output"):
            validator.preview_changes(FILL)
        self.assertEqual(self.output.read_bytes(), b"\xff\xfe")

    def test_citation_alias_created_after_startup_blocks_preview_and_save(self):
        """Recheck a citation symlink at write time even if the output bytes are unchanged."""
        citation = self.source.with_suffix(".aux")
        citation.write_text("\\citation{paper}")
        validator = BibTeXValidator(str(self.source), citation_file=citation)
        with patch.object(validator, "lookup", side_effect=confirmed):
            validator.validate_all(False)
        citation.rename(citation.with_suffix(".previous"))
        citation.symlink_to(self.source)
        for operation in (validator.preview_changes, validator.apply_changes):
            with self.assertRaisesRegex(SourceError, "overwrite the citation"):
                operation(FILL)
        self.assertEqual(self.source.read_bytes(), PAPER.encode())

    def test_preview_and_save_share_staleness_authorization_and_reparse_checks(self):
        """Unsafe, stale or unparseable changes can neither be previewed nor saved."""
        validator = self.validated(self.output)
        for operation in (validator.preview_changes, validator.apply_changes):
            for fields in ({"volume": "no-such-source"}, {"volume": "", "journal": "crossref"}):
                with self.assertRaises(SourceError):
                    operation({"paper": fields})
        self.source.write_text(PAPER + "\n% changed")
        for operation in (validator.preview_changes, validator.apply_changes):
            with self.assertRaisesRegex(SourceError, "changed since"):
                operation(FILL)
        self.assertFalse(self.output.exists())

        def unparseable(entry, offline):
            """BibTeX normalizes this URL to an empty field, losing the proposal."""
            result = confirmed(entry, offline)
            result["crossref"].data["url"] = "{}"
            return result

        self.source.write_text(PAPER[:-1] + ", url={https://example.org}}")
        validator = self.validated(self.output, lookup=unparseable)
        for operation in (validator.preview_changes, validator.apply_changes):
            with self.assertRaisesRegex(SourceError, "Reparsing"):
                operation({"paper": {"url": "crossref"}})
        self.assertFalse(self.output.exists())

    def test_retry_preserves_successes_and_order_across_worker_and_provider_failures(self):
        """Only still-failed records trigger requests, and edits unlock after full recovery."""
        papers = [PAPER.replace("paper", key) for key in ("good", "worker", "provider")]
        self.source.write_text("\n".join(papers))
        requests = Counter()

        def lookup(entry, offline):
            """One worker recovers immediately while one provider needs another attempt."""
            key = entry["ID"]
            requests[key] += 1
            if key == "worker" and requests[key] == 1:
                raise RuntimeError("worker stopped")
            if key == "provider" and requests[key] <= 2:
                return {"crossref": Evidence("failed", reason="retry later")}
            return confirmed(entry, offline)

        validator = self.validated(lookup=lookup)
        first = validator.results
        with patch.object(validator, "lookup", side_effect=lookup):
            second = validator.retry_failed()
            self.assertTrue(first[1].failed)
            self.assertFalse(second[1].failed)
            self.assertEqual(second[2].evidence["crossref"].status, "failed")
            with self.assertRaises(SourceError):
                validator.apply_automatic()
            final = validator.retry_failed()
            with self.assertRaises(SourceError):
                validator.retry_failed()
        self.assertEqual(
            [(r.entry_key, r.line) for r in final], [("good", 1), ("worker", 2), ("provider", 3)]
        )
        self.assertEqual(final[0], first[0])
        self.assertEqual(requests, {"good": 1, "worker": 2, "provider": 3})
        first[0].entry_key = "changed outside review"
        validator.apply_automatic()
        self.assertEqual(self.source.read_bytes().count(b"volume = {7}"), 3)

    def test_retry_refuses_offline_tampered_or_stale_reviews(self):
        """A stale source, changed evidence or offline selection cannot trigger requests."""
        offline = BibTeXValidator(str(self.source), offline=True)
        offline.validate_all(False)
        calls = []

        def failed(entry, offline):
            """Record every attempted external lookup and yield a retryable failure."""
            calls.append(entry["ID"])
            return {"crossref": Evidence("failed")}

        tampered = self.validated(lookup=failed)
        stale = self.validated(self.output, lookup=failed)
        tampered.results[0].entry_key = "other"
        self.output.write_bytes(b"external")
        for review in (offline, tampered, stale):
            with patch.object(review, "lookup", side_effect=failed), self.assertRaises(
                SourceError
            ):
                review.retry_failed()
        self.assertEqual(calls, ["paper", "paper"])

    def test_retry_aborts_on_external_change_before_publishing(self):
        """A file edit during metadata recovery leaves the previous generation intact."""
        validator = self.validated(lookup=lambda *a, **kw: {"crossref": Evidence("failed")})
        initial = validator.results

        def change_source(entry, offline):
            """Simulate an author saving the manuscript while the provider replies."""
            self.source.write_bytes(b"external change")
            return confirmed(entry, offline)

        with patch.object(validator, "lookup", side_effect=change_source), self.assertRaises(
            SourceError
        ):
            validator.retry_failed()
        self.assertIs(validator.results, initial)
        self.assertEqual(initial[0].evidence["crossref"].status, "failed")
        self.assertEqual(self.source.read_bytes(), b"external change")


class ManuscriptReviewTests(unittest.TestCase):
    """Exercise CLI startup and real ASGI responses without opening a browser or socket."""

    def setUp(self):
        """Use a manuscript with two uncited entries and two aliases for one paper."""
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.source = Path(directory.name) / "input.bib"
        self.source.write_text(PAPER + "\n@misc{z, year=2020}\n@misc{a, year=2021}\n")
        self.artifact = self.source.with_name("paper.aux")

    def run_review(self, *options, inspect=None):
        """Record live and final listings using the CLI's actual startup and lifespan."""
        listings = []

        def serve(app, port):
            """Exercise the frontend entry point and the same API the served bundle uses."""
            with TestClient(app, base_url="http://127.0.0.1") as client:
                self.assertEqual(client.get("/").status_code, 200)
                if inspect:
                    inspect(client, listings)
                listings.append(client.get("/api/entries").json())
            return 0

        args = [str(self.source), "--gui", "--no-progress", "--citations", str(self.artifact)]
        stderr = StringIO()
        with patch("reference_validator.live.serve_gui", serve), redirect_stderr(stderr):
            code = main([*args, *options])
        self.assertEqual(code, 0, stderr.getvalue())
        return listings

    def test_offline_aux_resolves_biblatex_aliases_and_preserves_cli_json(self):
        """A classic citation still reports an alias also cited by a biblatex command."""
        self.artifact.write_text("\\abx@aux@cite{0}{old}\n\\citation{old,missing,missing}")
        review = self.run_review("--offline")[0]
        expected = {
            "keys": ["old", "missing"],
            "undefined": ["old", "missing"],
            "wildcard": False,
            "error": "",
        }
        self.assertEqual(review["citations"], dict(expected, file="paper.aux", unused=["z", "a"]))
        output = StringIO()
        with redirect_stdout(output):
            code = main(
                [
                    str(self.source),
                    "--no-progress",
                    "--offline",
                    "--json",
                    "--citations",
                    str(self.artifact),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output.getvalue())["citations"], dict(expected, path=str(self.artifact))
        )
        self.artifact.write_text("\\citation{old}")
        citations = self.run_review("--offline")[0]["citations"]
        self.assertEqual(citations["undefined"], ["old"])
        self.assertEqual(citations["unused"], ["paper", "z", "a"])

    def test_bcf_set_members_count_as_cited_and_wildcard_suppresses_unused(self):
        """Set names are local to Biber, while aliases identify their owning entries."""
        self.artifact = self.artifact.with_suffix(".bcf")
        xml = (
            '<controlfile><citekey type="set" members="older, a, missing">group</citekey>'
            "<citekey> group, a </citekey></controlfile>"
        )
        self.artifact.write_text(xml)
        first = self.run_review("--offline")[0]["citations"]
        self.assertEqual(first["keys"], ["older", "a", "missing"])
        self.assertEqual(first["undefined"], ["missing"])
        self.assertEqual(first["unused"], ["z"])
        self.artifact.write_text(
            xml.replace("</controlfile>", "<citekey>*</citekey></controlfile>")
        )
        self.assertEqual(
            self.run_review("--offline")[0]["citations"], dict(first, wildcard=True, unused=[])
        )

    def test_bcf_set_names_as_members_require_real_bibliography_entries(self):
        """Biber looks up a set member even when its name also declares a dynamic set."""
        self.source.write_text(
            "".join(f"@misc{{{key}, year=2021}}\n" for key in ("aa", "bb", "cc"))
        )
        self.artifact = self.artifact.with_suffix(".bcf")
        self.artifact.write_text(
            '<controlfile><section number="1">'
            '<citekey type="set" members="aa,bb">bundleA</citekey><citekey>bundleA</citekey>'
            '<citekey type="set" members="bundleA,cc">bundleB</citekey><citekey>bundleB</citekey>'
            "</section></controlfile>"
        )
        output = StringIO()
        args = [str(self.source), "--offline", "--strict", "--json", "--no-progress"]
        with redirect_stdout(output):
            code = main([*args, "--citations", str(self.artifact)])
        self.assertEqual(code, 3)
        cli = json.loads(output.getvalue())["citations"]
        gui = self.run_review("--offline")[0]["citations"]
        for check in (cli, gui):
            self.assertEqual(check["keys"], ["aa", "bb", "bundleA", "cc"])
            self.assertEqual(check["undefined"], ["bundleA"])
        self.assertEqual(gui["unused"], [])

    def test_bcf_set_names_are_local_to_the_numbered_reference_section(self):
        """A later block in one section shares its sets, while another section does not."""
        self.artifact = self.artifact.with_suffix(".bcf")
        self.artifact.write_text(
            '<bcf:controlfile xmlns:bcf="https://sourceforge.net/projects/biblatex">'
            '<bcf:section number="0"><bcf:citekey type="set" members="old">group</bcf:citekey>'
            '</bcf:section><bcf:section number="1"><bcf:citekey>z</bcf:citekey>'
            '</bcf:section><bcf:section number="0"><bcf:citekey>group, a</bcf:citekey>'
            '</bcf:section><bcf:section number="2"><bcf:citekey>z, group</bcf:citekey>'
            "</bcf:section></bcf:controlfile>"
        )
        check = self.run_review("--offline")[0]["citations"]
        self.assertEqual(check["keys"], ["old", "z", "a", "group"])
        self.assertEqual(check["undefined"], ["group"])
        self.assertEqual(check["unused"], [])

    def test_shared_alias_in_bcf_locks_review_without_guessing_the_owner(self):
        """Biber can emit both a canonical key and its unresolved alias in one BCF."""
        self.source.write_text(
            "@misc{foo, year=2020, ids={alias}}\n@misc{bar, year=2021, ids={alias}}\n"
        )
        self.artifact.write_text("\\abx@aux@cite{0}{foo}")
        direct = self.run_review("--offline")[0]["citations"]
        self.assertEqual(direct["error"], "")
        self.assertEqual(direct["unused"], ["bar"])

        self.artifact = self.artifact.with_suffix(".bcf")
        self.artifact.write_text(
            "<controlfile><citekey>foo</citekey><citekey>alias</citekey></controlfile>"
        )
        listing = self.run_review("--offline")[0]
        check = listing["citations"]
        for text in ("Ambiguous", "alias", "foo", "bar", "ids", "recompile"):
            self.assertIn(text, check["error"])
        self.assertIn(check["error"], " ".join(listing["issues"]))
        self.assertEqual(check["unused"], [])
        output = StringIO()
        with redirect_stdout(output):
            code = main(
                [
                    str(self.source),
                    "--offline",
                    "--no-progress",
                    "--json",
                    "--citations",
                    str(self.artifact),
                ]
            )
        self.assertEqual(code, 0)
        self.assertEqual(
            json.loads(output.getvalue())["citations"],
            dict(
                path=str(self.artifact),
                keys=["foo", "alias"],
                undefined=[],
                wildcard=False,
                error="",
            ),
        )

    def test_wildcard_does_not_hide_an_ambiguous_alias_and_direct_keys_take_priority(self):
        """Resolve real citekeys first while keeping explicit wildcard findings visible."""
        owners = "@misc{foo, year=2020, ids={shared}}\n@misc{bar, year=2021, ids={shared}}\n"
        self.source.write_text(owners)
        self.artifact.write_text("\\abx@aux@cite{0}{shared,missing,*}")
        check = self.run_review("--offline")[0]["citations"]
        self.assertIn("shared", check["error"])
        self.assertEqual(check["undefined"], ["missing"])
        self.assertTrue(check["wildcard"])
        self.assertEqual(check["unused"], [])
        self.source.write_text(owners + "@misc{shared, year=2022}\n")
        self.artifact.write_text("\\abx@aux@cite{0}{shared}")
        direct = self.run_review("--offline")[0]["citations"]
        self.assertEqual(direct["error"], "")
        self.assertEqual(direct["unused"], ["foo", "bar"])

    def test_missing_or_broken_artifact_never_claims_unused_entries(self):
        """On read or parse error, discard partial keys and keep the diagnostics visible."""
        for data in (None, "\\citation{old,missing,*}\n\\citation{broken"):
            if data:
                self.artifact.write_text(data)
            listing = self.run_review("--offline")[0]
            check = listing["citations"]
            self.assertTrue(check["error"])
            self.assertTrue(listing["issues"])
            self.assertFalse(check["wildcard"])
            self.assertEqual([check[key] for key in ("keys", "unused", "undefined")], [[], [], []])

    def test_live_citations_are_stable_when_providers_finish(self):
        """Read one artifact once and keep those findings through progress and completion."""
        self.artifact.write_text("\\citation{paper}")
        release = Event()

        def lookup(entry, offline):
            """Keep the first entry pending through the initial browser read."""
            if entry["ID"] == "paper":
                release.wait(3)
            return {"crossref": Evidence("absent")}

        def inspect(client, listings):
            """Change the artifact after startup and let the final snapshot publish."""
            try:
                listings.append(client.get("/api/entries").json())
                self.artifact.write_text("\\citation{a}")
            finally:
                release.set()
            deadline = monotonic() + 3
            while client.get("/api/progress").json()["running"]:
                if monotonic() > deadline:
                    self.fail("Live validation did not finish")

        with patch.object(BibTeXValidator, "lookup", side_effect=lookup):
            interim, final = self.run_review(inspect=inspect)
        self.assertTrue(interim["progress"]["running"])
        self.assertFalse(final["progress"]["running"])
        self.assertEqual(interim["citations"], final["citations"])
        self.assertEqual(final["citations"]["unused"], ["z", "a"])

    def test_gui_rejects_citation_overwrite_for_implicit_and_explicit_outputs(self):
        """A symlink alias of the source is protected even without --output."""
        self.artifact.symlink_to(self.source)
        original = self.source.read_bytes()
        with patch(
            "reference_validator.live.serve_gui", side_effect=AssertionError("unsafe startup")
        ):
            for options in ([], ["--output", str(self.artifact)]):
                errors = StringIO()
                with redirect_stderr(errors):
                    code = main(
                        [
                            str(self.source),
                            "--gui",
                            "--offline",
                            "--citations",
                            str(self.artifact),
                            *options,
                        ]
                    )
                self.assertEqual(code, 2)
                self.assertRegex(errors.getvalue(), "overwrite the citation|Unsafe output path")
        self.assertEqual(self.source.read_bytes(), original)
