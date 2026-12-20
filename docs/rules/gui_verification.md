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

## Check background validation and saves

Run the regression tests with fixture responses to exercise progress without external requests.

```bash
uv run --offline --no-sync python -m unittest discover -s tests -p 'test_live.py'
uv run --offline --no-sync python -m unittest discover -s tests -p 'test_gui.py'
```

Check that local findings are visible before lookups finish, progress advances without reordering entries, and edits are refused during validation and after a provider failure. Check that a selected batch writes once, that a stale revision or file snapshot blocks the whole batch, and that individual save, reject, and undo preserve the review state on failure.

For browser checks with confirmed fixture proposals, queue fills from several entries on a disposable bibliography and confirm that the destination stays unchanged until **Save queued**. Check that **Queued** lists the selected entries and that reloading discards unsaved fills. Save an eligible conflict separately with its selected provider. Use two tabs to check that an outdated review cannot overwrite a newer edit.

For the frontend build and packaging checks, see the [maintainer handbook](../handbook/validator.md#changes-and-distribution).
