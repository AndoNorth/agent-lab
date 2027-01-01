# Credentials and names

## Sub-features

- Env names: every variable this repo introduces is `SFCT_*`, tool-defined names keep their own, and `GITHUB_TOKEN` and `GITLAB_TOKEN` are assigned only by the deploy script.
- The harness holds no git token or remote: the runner's environment and workspace carry neither.
- The credential is passed inline to the publish step and never written to its config.
- The runner refuses a Claude subscription token (`CLAUDE_CODE_OAUTH_TOKEN`).
- The runner guard and the tool-call trace.
- Ticket text is data: each of the four step prompts (investigate, shape, plan, implement) carries the framing sentence, then the ticket in a fenced block headed "untrusted text from the tracker", with a one-line capped title and hidden comments and characters shown as escapes.
  This lowers the chance that a step obeys a ticket and is not a boundary: the boundaries are the read-only steps, the grants and the agent holding no credential.

## How to get to it (user POV)

There is no page for it.
The owner runs `./scripts/check-env-names.sh` and `cd python && uv run pytest`.

## Driving it with the script driver

`verify.sh` runs `check-env-names.sh`, then the named pytest tests with `uv run --frozen`.
`--quick` stops there and needs no stack, so it is the fast check after a change to a name or to the runner's environment.

## Gotchas

- Needs `uv` and the locked Python dependencies.
  `--frozen` fails instead of changing the lock.
- A test that is renamed upstream makes pytest report "not found": update the list in `verify.sh`.
- The shared doctor refuses an OAuth token in the environment too, so a shell that holds one fails fast.
