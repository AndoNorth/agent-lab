# Scripts

The scripts in `scripts/` start the stacks, check the system and keep the repo tidy.
Run them from the repository root.
Each script's header comment says what it needs and what it prints.

## Start and stop

| Script | Does |
| ------ | ---- |
| [stack.sh](stack.sh) | Starts or stops the three stacks (Temporal, n8n, ticket-agent) in one profile, then deploys the n8n workflows. `down` also removes the shared network `up` created, once no container is on it. `SFCT_MOCK_DISPATCH_KEY` adds the mock stack's stand-in dispatch host, and `SFCT_DISPATCH_CLAUDE=real` gives it the runner's own `claude` |
| [bootstrap-n8n-owner.sh](bootstrap-n8n-owner.sh) | Turns a fresh n8n with no owner into one the deploy and check scripts can drive, with instance-level MCP on |
| [ollama-private.sh](ollama-private.sh) | Runs a private Ollama for the live profile with the context length the harness needs |

## Gate a change

| Script | Does |
| ------ | ---- |
| [check.sh](check.sh) | The quick local gate: env names, and format, lint, types and unit tests for the Python and web code, and the workspace checks |
| [check-env-names.sh](check-env-names.sh) | Fails when a variable this repo introduced is not prefixed `SFCT_` |
| [release.sh](release.sh) | Computes the next engine version from the subjects since the last tag and publishes a GitHub Release with the generated notes (`--dry-run` tags nothing); run by the Release workflow |
| [check-workspace-template.sh](check-workspace-template.sh) | Checks the AI workspace template in `workspace-template/` |
| [build-workspace.sh](build-workspace.sh) | Builds a deployed AI workspace from `workspace-template/` plus a layer from `workspaces/` at a commit, leaving the copy's run state alone |
| [test-build-workspace.sh](test-build-workspace.sh) | Tests that build records its commit, layer and inventory in .workspace-build.json and keeps a copy's run records, artifacts, worktrees and uncommitted work |
| [test-stack-network.sh](test-stack-network.sh) | Tests that `stack.sh down` removes the network `up` created only once no container, running or stopped, is on it, on the real Docker daemon with a stack suffix of its own |
| [test-prune-stale.sh](test-prune-stale.sh) | Tests that `prune-stale.sh` of the verify skill removes the stack of a deleted checkout, whole, and the volumes and built images a stopped stack left once the checkout it recorded is deleted, and leaves a stack whose checkout exists, the volumes and images of a stopped stack that recorded no checkout and other resources alone, on stacks `docker compose` makes and builds on the real Docker daemon |
| [export-diagrams.sh](export-diagrams.sh) | Regenerates the stale `.drawio.svg` exports, or with `--check` tells you one is stale or an embed names a missing export |

## Check the running system

These need the stacks up on the mock profile unless noted.

| Script | Does |
| ------ | ---- |
| [check-ticket-agent.sh](check-ticket-agent.sh) | End-to-end check of the ticket-agent system through n8n |
| [check-ports.sh](check-ports.sh) | Checks that a tracker and a code host behave as the port contract says, whichever backend serves them |
| [check-local-backends.sh](check-local-backends.sh) | The file tracker and the local code host, through n8n and the whole worker path |
| [check-jira-tracker.sh](check-jira-tracker.sh) | The read-only JIRA tracker, through n8n and the whole run |
| [check-gitlab.sh](check-gitlab.sh) | What the GitLab code host does beyond the neutral contract |
| [check-targets.sh](check-targets.sh) | Run targets: the targets route and what a run start accepts |
| [check-guardrails.sh](check-guardrails.sh) | Budget, rate limits, retries, pause and the offline worker, end to end |
| [check-ci-watch.sh](check-ci-watch.sh) | The CI watch step on a mock merge request whose CI fails |
| [check-token-leak.sh](check-token-leak.sh) | Fails if a per-run token appears where it must not: a fake token on a run it starts, or with `--run <id> [--finish]` the real token of a run at its merge request gate |
| [test-check-token-leak.sh](test-check-token-leak.sh) | Tests the logic of the leak check with shims, no stack needed |
| [test-live-pass-args.sh](test-live-pass-args.sh) | Tests the refusals of `live-pass.sh --claude-token-file` on a copy beside stubs, no stack and no sandbox needed |
| [test-live-pass-cancel.sh](test-live-pass-cancel.sh) | Tests that a failed live pass cancels the run it started before the reset, and nothing else, on a copy beside stubs and a curl shim, no stack and no sandbox needed |
| [test-check-live.sh](test-check-live.sh) | Tests that `check-live.sh --run` fails a run whose implement step had an Edit or Write refused, or whose refusals are not known, and passes one whose only refusal was a Bash command, on a copy beside a stub and a curl shim serving two recorded live runs, no stack and no sandbox needed |
| [smoke-test-n8n.sh](smoke-test-n8n.sh) | Creates a throwaway webhook workflow in n8n, calls it and removes it |
| [seed-runs.sh](seed-runs.sh) | Starts a fixed set of twelve runs and drives each to its end, so the run list and the metrics have data (needs `SFCT_RATE_CAP_PER_HOUR=50`) |

## Live profile and sandbox

| Script | Does |
| ------ | ---- |
| [check-live.sh](check-live.sh) | End-to-end check of the live profile with a real local model, or with `--run ID` a run a person started on the stand-in dispatch host with their own token |
| [live-pass.sh](live-pass.sh) | One command for a live pass on the sandbox repo, from a clean sandbox to a clean sandbox, with a local model or with `--stand-in` the real claude on the stand-in dispatch host; `--dogfood` runs one issue of this repo itself and leaves the pull request open |
| [seed-sandbox.sh](seed-sandbox.sh) | Seeds the sandbox repo the live profile works on |
| [reset-sandbox.sh](reset-sandbox.sh) | Puts the sandbox repo back to the state the seed made |
| [verify-sandbox.sh](verify-sandbox.sh) | Prints a sandbox ticket as GitHub holds it, independent of the app |
| [doctor-dogfood.sh](doctor-dogfood.sh) | Read-only doctor for a dogfood pass: the token, Actions access, the six labels, the targets file and, with `--ticket`, the issue |
| [create-agent-labels.sh](create-agent-labels.sh) | Creates the six `agent:*` labels on the repo, leaving existing ones alone (`--dry-run` lists them) |
| [verify-dogfood.sh](verify-dogfood.sh) | After a dogfood pass: the pull request is open, its title passes `python/title_check.py`, and its CI has run and not failed; never merges |
| [check-dogfood-rehearsal.sh](check-dogfood-rehearsal.sh) | The mock-profile rehearsal's check: both gates, then the merge request record in the local code host |
| [test-stack-targets.sh](test-stack-targets.sh) | Tests that `stack.sh up` on live GitHub refuses a targets file naming another repo, with a stub docker |
| [test-create-agent-labels.sh](test-create-agent-labels.sh) | Tests that the label script creates only the missing labels, against a stand-in API |
| [test-doctor-dogfood.sh](test-doctor-dogfood.sh) | Tests each refusal of the dogfood doctor against a stand-in GitHub API |

## Workflows and environment

| Script | Does |
| ------ | ---- |
| [deploy-workflows.sh](deploy-workflows.sh) | Upserts the workflows into n8n through the REST API and activates them |
| [export-workflows.sh](export-workflows.sh) | Exports all n8n workflows as JSON files into `workflows/` |
| [import-workflows.sh](import-workflows.sh) | Imports the workflow JSON files from `workflows/` into n8n |
| [migrate-env-names.sh](migrate-env-names.sh) | Renames old variable prefixes in an env file to `SFCT_` |
| [verify-owed.sh](verify-owed.sh) | Says which `verify-sfct-*` domains a branch owes, from the path tags in `.gitattributes`, and whether a passing run still covers it, and checks the diagram exports when the branch changed a diagram; the pre-push hook runs it |
| [install-hooks.sh](install-hooks.sh) | Registers the verify-owed git hooks (commit note, push check) in the clone's shared git config |
| [test-verify-owed.sh](test-verify-owed.sh) | Scratch-repo journeys for the two scripts above and `export-diagrams.sh`, and a check that the `.gitattributes` tags name real ids and skills |
| [test-verify-run.sh](test-verify-run.sh) | Scratch-repo journeys for the verify skills' `run.sh`: a domain's `prepare.sh`, `verify.sh` or `drive.sh` that is not executable stops the run, naming the file |
| [install-skills.sh](install-skills.sh) | Restores the skills listed in `skills-lock.json` into `.claude/skills/` |

The setup guides say when to run which: [repo-setup.md](../docs/guides/repo-setup.md) and [dev-env-setup.md](../docs/guides/dev-env-setup.md).
