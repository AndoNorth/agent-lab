# Scripts

The scripts in `scripts/` start the stacks, check the system and keep the repo tidy.
Run them from the repository root.
Each script's header comment says what it needs and what it prints.

## Start and stop

| Script | Does |
| ------ | ---- |
| [stack.sh](../../scripts/stack.sh) | Starts or stops the three stacks (Temporal, n8n, ticket-agent) in one profile, then deploys the n8n workflows |
| [bootstrap-n8n-owner.sh](../../scripts/bootstrap-n8n-owner.sh) | Turns a fresh n8n with no owner into one the deploy and check scripts can drive |
| [ollama-private.sh](../../scripts/ollama-private.sh) | Runs a private Ollama for the live profile with the context length the harness needs |

## Gate a change

| Script | Does |
| ------ | ---- |
| [check.sh](../../scripts/check.sh) | The quick local gate: env names, and format, lint, types and unit tests for the Python and web code |
| [check-env-names.sh](../../scripts/check-env-names.sh) | Fails when a variable this repo introduced is not prefixed `SFCT_` |
| [check-workspace-template.sh](../../scripts/check-workspace-template.sh) | Checks the AI workspace template in `workspace-template/` |
| [export-diagrams.sh](../../scripts/export-diagrams.sh) | Regenerates the `.drawio.svg` exports, or with `--check` tells you one is stale |

## Check the running system

These need the stacks up on the mock profile unless noted.

| Script | Does |
| ------ | ---- |
| [check-ticket-agent.sh](../../scripts/check-ticket-agent.sh) | End-to-end check of the ticket-agent system through n8n |
| [check-ports.sh](../../scripts/check-ports.sh) | Checks that a tracker and a code host behave as the port contract says, whichever backend serves them |
| [check-local-backends.sh](../../scripts/check-local-backends.sh) | The file tracker and the local code host, through n8n and the whole worker path |
| [check-jira-tracker.sh](../../scripts/check-jira-tracker.sh) | The read-only JIRA tracker, through n8n and the whole run |
| [check-gitlab.sh](../../scripts/check-gitlab.sh) | What the GitLab code host does beyond the neutral contract |
| [check-targets.sh](../../scripts/check-targets.sh) | Run targets: the targets route and what a run start accepts |
| [check-guardrails.sh](../../scripts/check-guardrails.sh) | Budget, rate limits, retries, pause and the offline worker, end to end |
| [check-ci-watch.sh](../../scripts/check-ci-watch.sh) | The CI watch step on a mock merge request whose CI fails |
| [check-token-leak.sh](../../scripts/check-token-leak.sh) | Fails if a per-run token appears where it must not |
| [test-check-token-leak.sh](../../scripts/test-check-token-leak.sh) | Tests the logic of the leak check with shims, no stack needed |
| [smoke-test-n8n.sh](../../scripts/smoke-test-n8n.sh) | Creates a throwaway webhook workflow in n8n, calls it and removes it |

## Live profile and sandbox

| Script | Does |
| ------ | ---- |
| [check-live.sh](../../scripts/check-live.sh) | End-to-end check of the live profile with a real local model |
| [live-pass.sh](../../scripts/live-pass.sh) | One command for a live pass on the sandbox repo, from a clean sandbox to a clean sandbox |
| [seed-sandbox.sh](../../scripts/seed-sandbox.sh) | Seeds the sandbox repo the live profile works on |
| [reset-sandbox.sh](../../scripts/reset-sandbox.sh) | Puts the sandbox repo back to the state the seed made |
| [verify-sandbox.sh](../../scripts/verify-sandbox.sh) | Prints a sandbox ticket as GitHub holds it, independent of the app |

## Workflows and environment

| Script | Does |
| ------ | ---- |
| [deploy-workflows.sh](../../scripts/deploy-workflows.sh) | Upserts the workflows into n8n through the REST API and activates them |
| [export-workflows.sh](../../scripts/export-workflows.sh) | Exports all n8n workflows as JSON files into `workflows/` |
| [import-workflows.sh](../../scripts/import-workflows.sh) | Imports the workflow JSON files from `workflows/` into n8n |
| [migrate-env-names.sh](../../scripts/migrate-env-names.sh) | Renames old variable prefixes in an env file to `SFCT_` |
| [install-skills.sh](../../scripts/install-skills.sh) | Restores the skills listed in `skills-lock.json` into `.claude/skills/` |

The setup guides say when to run which: [repo-setup.md](repo-setup.md) and [dev-env-setup.md](dev-env-setup.md).
