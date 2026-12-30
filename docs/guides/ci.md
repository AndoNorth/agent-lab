# CI

> `.github/workflows/ci.yml` runs on every pull request and every push to `main`.
> It uses no secret and has read-only permissions (`contents: read`), and the mock stack runs on dummy tokens and a canned LLM, so it needs no network model and no account.
> Each job runs the same commands as the local ones in [dev-env-setup.md](dev-env-setup.md), so a red check reproduces on your machine.

The check names a pipeline step can wait for are `Python tests`, `Web tests, lint and build`, `Workspace template and agent-lab layer` and `Mock stack checks`.
They are reported on the PR as ordinary check runs (`gh-axi pr checks`, `gh-axi run list`).

## Title checks

`.github/workflows/titles.yml` is a second workflow with two jobs, `PR title` and `Main subjects`.
`PR title` runs on every PR, and again when its title is edited, and fails naming what is wrong; `Main subjects` lists subjects not in the form after a push to main and never fails.
Both run `python3 python/title_check.py`, see [releases.md](releases.md#titles-are-checked).

## Required checks

The repository ruleset `main: PR title and CI` requires the four CI checks above and `PR title` on every PR into `main`, so a PR merges only once all five pass.
`Main subjects` runs only on a push to `main`, so it is not required.
The ruleset matches a check by its job name, so renaming one of these jobs blocks every PR: the old name never reports again.
When a PR renames one, the repo owner renames the required check in the ruleset (Settings, Rules, Rulesets) as that PR merges, and open PRs report the new name once they are brought up to date with `main`.

## Run each job locally

Needs the tools from [repo-setup.md](repo-setup.md#prerequisites).

**Python tests**

```bash
cd python && uv run --frozen ruff format --check && uv run --frozen ruff check && uv run --frozen pytest
```

**Web tests, lint and build**

```bash
cd web && vp install && npm run fmt:check && npm test && npm run lint && npm run build
```

**Workspace template and agent-lab layer**

```bash
./scripts/check-workspace-template.sh && ./workspace-template/.claude/hooks/test-guard.sh
./scripts/build-workspace.sh /tmp/deployed && ./scripts/check-workspace-template.sh /tmp/deployed && /tmp/deployed/.claude/hooks/test-guard.sh
./scripts/test-build-workspace.sh
```

**Mock stack checks**

```bash
SFCT_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1 --mock-admin http://localhost:8000/_admin
./scripts/check-ticket-agent.sh

SFCT_RATE_CAP_PER_HOUR=50 SFCT_CODEHOST_BACKEND=gitlab ./scripts/stack.sh mock up
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1 --mock-admin http://localhost:8000/_admin
./scripts/check-gitlab.sh
SFCT_CODEHOST_BACKEND=gitlab ./scripts/check-ticket-agent.sh

SFCT_RATE_CAP_PER_HOUR=50 SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh mock up
./scripts/check-local-backends.sh

SFCT_RATE_CAP_PER_HOUR=50 SFCT_TRACKER_BACKEND=jira ./scripts/stack.sh mock up
./scripts/check-ports.sh http://localhost:8310 http://localhost/webhook/int --ticket HOOK-102
./scripts/check-jira-tracker.sh
```

The GitLab step is the mixed run, a GitHub tracker with the GitLab code host, against the mock GitLab in `python/mock_apis/gitlab.py`.

The ticket-agent check starts more runs an hour than the default run-start cap of 5, so the stack is brought up with `SFCT_RATE_CAP_PER_HOUR=50`.
`check-guardrails.sh` is not in CI: it takes about 4.5 minutes and stops the worker, so it is a local check to run before pushing a change to the workflow, gateway, budget or retry code ([dev-env-setup.md](dev-env-setup.md#guardrails-and-the-dev-drawer)).
This job needs the env files and an n8n API key first, see [dev-env-setup.md](dev-env-setup.md#3-ticket-agent-stack-and-profiles).
CI has no setup wizard, so it creates the owner and the key with `scripts/bootstrap-n8n-owner.sh` against a fresh n8n, and `scripts/stack.sh` then deploys the workflows with it.
Do not run that script against an n8n you use: it only works on an instance with no owner yet.

If another stack holds the default ports, run a second copy with `SFCT_STACK_SUFFIX`, see the header of `scripts/stack.sh`.

## Pinned actions

Actions are pinned to a commit SHA with the release in a comment, and each release is at least two weeks old when pinned.
Bump them by hand, one at a time, after checking the release notes.
