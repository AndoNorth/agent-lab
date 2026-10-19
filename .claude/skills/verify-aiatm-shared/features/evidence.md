# Evidence

## Sub-features

- The run directory `$AIATM_VERIFY_EVIDENCE_DIR/<domain>/<run-id>/` with the transcript, the summary, the stack listing, container logs on a failure, and each driver's screenshots, data and traces.
- Redaction: `scripts/secrets.sh` replaces every secret value in a stream with `<redacted:NAME>`.
- The secret scan: `secrets.sh --scan <dir>` fails when a secret value is in any file under the directory.
- Publishing: `publish-evidence.sh` puts chosen files on the `verify-evidence` branch and prints commit-pinned links.
- The PR body check: `check-mr-body.sh`.

## How to get to it (user POV)

The owner reads the console output of a check script and looks at the app.
Here the same output is kept:

```bash
ls $AIATM_VERIFY_EVIDENCE_DIR/ports/latest/
jq . $AIATM_VERIFY_EVIDENCE_DIR/web/latest/summary.json
```

## Driving it with the harness

`run.sh` does all of it.
The secrets it knows are the ones named in `secrets.sh`: the integration key, the n8n and database secrets, the git tokens, the Anthropic keys and the JIRA token, read from the env files of the copy (on the live profile, the owner's own env files, see `verify-aiatm-sandbox`) and from the environment.
To check the redaction by hand: `echo "$AIATM_INTEGRATION_KEY" | $S/secrets.sh` prints `<redacted:AIATM_INTEGRATION_KEY>`.
To put a run in a PR, follow [../reporting-evidence.md](../reporting-evidence.md).

## Gotchas

- Evidence on the machine is not evidence for a reviewer: paste the content into the PR, and link only commit-pinned files.
- The default directory is `.verify-evidence/` at the repo root, gitignored.
  A worktree has its own.
- A value shorter than eight characters is not treated as a secret, so a dummy password such as `mock` is left alone.
- `stack/` in the evidence directory holds the copy's env files, which carry its random secrets (mode 600, gitignored).
  It is state, not evidence: the secret scan covers each run directory, and `publish-evidence.sh` takes only the files you name, never an env file.
- Playwright traces can hold request bodies: they stay local and are never published.
