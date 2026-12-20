# Verifying the local review interface

The GUI starts its loopback server after bibliography validation. Use an offline run for startup and navigation checks. A run with live providers may take longer because it performs lookups before opening the browser.

## Start the review

From the repository root with dependencies installed, run the command in a terminal. This example uses the checked-in test bibliography and port 8080.

```bash
uv run --offline --no-sync bibtex-validator references_test.bib --offline --gui --port 8080
```

The validator attempts to open the browser automatically. For a manual check, wait until the local HTTP endpoints respond. In a second terminal, run the following.

```bash
curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8080/ > /dev/null
curl --fail --silent --show-error --max-time 2 http://127.0.0.1:8080/api/entries
```

Confirm that the response lists entries from the chosen fixture, then navigate to the address printed by the validator. Select an entry and open **Provider checks** to verify that the provider statuses are skipped. The offline session exercises local findings and navigation. The GUI regression tests exercise saving and undoing confirmed proposals with deterministic evidence.

## Diagnose startup and stop the review

If the HTTP check fails, read the validator's terminal output. A process still validating may need time before binding. If the port is already in use, choose another port and use that same port in the HTTP check. Stop your validator with Ctrl-C in its terminal when verification is complete.
