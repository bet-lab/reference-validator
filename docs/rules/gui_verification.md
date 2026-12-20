# Verifying the local review interface

## Start the review

From the repository root with dependencies installed, run the checked-in fixture on loopback.

```bash
uv run --offline --no-sync bibtex-validator references_test.bib --offline --gui --port 8080
```

The validator attempts to open the browser automatically. If needed, open the address it prints. Use these checks in a second terminal to verify the served bundle and review data.

```bash
curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8080/ -o /dev/null
curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8080/review.js -o /dev/null
curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8080/review.css -o /dev/null
curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8080/api/entries
```

Check the list and detail against the fixture. Confirm source order, search by citekey, author, title, year, or DOI, and navigation with the documented shortcuts. Confirm local errors appear under **Errors** and **Needs attention**, and that provider checks are skipped and entries remain unverified.

If startup fails, check the terminal for input or binding errors. To retry on another port, use the same port in the launch command and the HTTP checks. Stop the validator with Ctrl-C.

## Check a compiled manuscript

Run the review with the manuscript's bibliography and one compiled artifact. Substitute the corresponding `.aux` file for `manuscript.bcf` to exercise LaTeX auxiliary records.

```bash
uv run --offline --no-sync bibtex-validator references.bib --offline --gui --citations manuscript.bcf
```

Open **Submission checks** and compare undefined citekeys and unused entries with the supplied artifact. Check that a biblatex alias counts toward its owning entry. A wildcard suppresses the unused list while explicitly cited missing keys still appear. Restart with an unreadable artifact and confirm that the review explains the error and locks edits.

## Check background validation and saves

Run the regression tests with fixture responses to exercise progress without external requests.

```bash
uv run --offline --no-sync python -m unittest discover -s tests -p 'test_live.py'
uv run --offline --no-sync python -m unittest discover -s tests -p 'test_gui.py'
uv run --offline --no-sync python -m unittest discover -s tests -p 'test_review_core.py'
uv run --offline --no-sync python -m unittest discover -s tests -p 'test_review_api.py'
```

Check that local findings are visible before lookups finish, entries remain in source order as progress advances, and edits are refused during validation and after a provider failure. Retry the failed entries and confirm that previously successful records remain unchanged. Check that a stale revision or file snapshot blocks the whole batch and that failed actions preserve the review state.

## Exercise the browser

With Google Chrome installed, run the [workflow's browser tests](../../.github/workflows/tests.yml) against the bundled assets. The tests route Chrome requests to the local app and use fixture provider responses.

```bash
REFERENCE_VALIDATOR_REQUIRE_CHROME=1 uv run --locked --with 'playwright==1.66.1' \
  python -m unittest discover -s tests -p test_review_browser.py -v
```

For manual checks, use confirmed fixture proposals and a disposable bibliography.

1. Restrict the search to one entry and compare **Queue results** with **Queue all**. Reveal the hidden fields and check the full selection under **Queued**.
2. Reload at the same address and port with browser storage enabled. Choose **Resume** and confirm the eligible queued fills return without changing either file.
3. Open **Save queued**. Verify the destination and BibTeX diff, then cancel. Check that the queue and both files are unchanged. Reopen the preview and select **Confirm save**. Compare the resulting bytes with the preview.
4. Undo the batch from the action notice. Confirm the reverse diff restores all saved fields together. Preview and confirm an eligible conflict separately with its selected provider.
5. Use two tabs to check that an outdated review cannot overwrite a newer edit.

For the frontend build and packaging checks, see the [maintainer handbook](../handbook/validator.md#changes-and-distribution).
