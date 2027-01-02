# Dev environment setup

> Bring up the local stacks and connect MCP, ready for the Python SDK work.
> Scope: local Docker Compose stacks only (`stacks/n8n`, `stacks/temporal`, `stacks/ticket-agent`).
> Needs [repo-setup.md](repo-setup.md) done first (prerequisites, `stacks/n8n/.env`, skills).
> Check [Gotchas](#gotchas) before assuming something is broken.

## 0. Check for a running stack

```bash
docker ps --format '{{.Names}}' | grep -E 'n8n|temporal'
```

All stacks share the `ai-atm` Docker network, and n8n must be running before `./scripts/deploy-workflows.sh`.
Create the network once, and set the shared integration key before the first start:

```bash
docker network create ai-atm
openssl rand -hex 24    # put this as SFCT_INTEGRATION_KEY in stacks/n8n/.env
```

Use the same value as `SFCT_INTEGRATION_KEY` in `stacks/ticket-agent/.env` (section 3).

## 1. n8n stack

```bash
docker compose -f stacks/n8n/compose.yaml up -d
```

Open http://localhost and create your account on first run.
Direct access without Traefik: http://localhost:5678.

## 2. Temporal stack

```bash
docker compose -f stacks/temporal/compose.yaml up -d
```

gRPC on `localhost:7233`, UI on http://localhost:8233, namespace `default`.
SQLite-backed dev server, data persists in the `temporal_data` volume.

## 3. Ticket-agent stack and profiles

The ticket agent runs in one of two profiles.
`live` is a real run: GitHub issues and pull requests on a sandbox repo, and a real Ollama.
`mock` has no network, no GPU and no token: GitHub-shaped fakes, a bare git remote and a canned LLM.
One script starts all three stacks in a profile and deploys the n8n workflows for the chosen backends:

```bash
./scripts/stack.sh mock up         # no token, no GPU: the quickest way to a working system
./scripts/stack.sh live up         # real GitHub sandbox and Ollama in compose (needs the token below)
SFCT_OLLAMA=host ./scripts/stack.sh live up   # live, using the Ollama already running on this host
./scripts/stack.sh <profile> status
./scripts/stack.sh <profile> down
```

`stack.sh` takes the settings of the profile from `stacks/*/live.env` and `stacks/*/mock.env`.
The secrets stay in the gitignored `.env` files, so copy the examples first:

```bash
cp stacks/ticket-agent/.env.example stacks/ticket-agent/.env   # SFCT_INTEGRATION_KEY, and SFCT_GIT_TOKEN for live
```

`SFCT_INTEGRATION_KEY` must match `stacks/n8n/.env`.
`SFCT_REDEEM_KEY` is the only key the agent runner holds: the wrapper accepts it on `POST /secrets/{handle}/redeem` and `GET /secrets/{handle}` and nowhere else.
`stack.sh` makes one with the other keys on a fresh clone.
An `.env` made before it existed leaves it empty, and the runner then falls back to the integration key, so add one (`openssl rand -hex 24`) to narrow the runner.
`SFCT_TRACKER_BACKEND` and `SFCT_CODEHOST_BACKEND` choose which backend serves each port, and default to `github`.
Workflows for the other backends are not deployed, and the n8n workflows keep one name per operation whichever backend runs.
Switching profile or backend recreates the Temporal volume, so the run list never mixes histories.
The base images in `python/Dockerfile` (Python, uv and Node) are pinned by digest.
To move to a newer base, pull the tag, read its digest with `docker buildx imagetools inspect <image>:<tag>`, and replace the `@sha256:` value, then rebuild.
`stack.sh` refuses to do that while a run is still going, unless `--force` is given.

Every published port is bound to `127.0.0.1` only.
The agent runner has no route to n8n, the wrapper or Temporal: it sits on its own `agent-net` network and reaches only the model host and the git remote.

### The sandbox token (live)

The live profile writes to one repo, set by `SFCT_GITHUB_REPO` (default `AndoNorth/ai-atm-sandbox`).
Create a fine-grained personal access token restricted to that repo with Issues, Pull requests and Contents (all read and write).
Put it in `stacks/ticket-agent/.env` as `SFCT_GIT_TOKEN`, the only token to set.
On a private repo a fine-grained token cannot read a pull request's check runs, because GitHub gives it no Checks permission (a public repo's check runs are served to any token). When the check runs read is refused, the pull request read falls back to the head commit's GitHub Actions runs and their jobs, which a fine-grained token with Actions read may call, and maps each job to a check; a classic token with `repo` scope keeps the check runs read. A token with neither read gets the pull request without its CI checks.
The deploy script fills `GITHUB_TOKEN` from it (see [Env names](#env-names)).
That single value feeds n8n's `GitHub Token` credential (rewritten by `./scripts/deploy-workflows.sh` on every run, so a rotated token takes effect on the next deploy) and the runner's push.
The runner passes it to git through a credential helper, so it is never in the harness environment or `.git/config`.
Never paste the token into an issue, a pull request or a log.

Seed a fresh sandbox repo once:

```bash
./scripts/seed-sandbox.sh
```

It pushes the first commit (a small sample package from `seeds/sandbox-package/`), creates the `agent:*` status labels and the project, type and priority labels, and opens the live tickets from `seeds/tickets.json`: BUG-401 and BUG-403, the two small bugs a local model fixed in the live runs, and the vague BUG-404.
The features in the file (HOOK-102, BILL-203, AUTH-303) stay in the mock profile, because `gemma4:latest` did not pass them.
It is idempotent, never edits an existing issue and writes only to `SFCT_GITHUB_REPO`.
A refused write names the token permission that is missing.
Against the mock service it runs the same labels and issues: `GITHUB_API_URL=http://localhost:8000/github SFCT_GITHUB_REPO=mock/sandbox SFCT_GIT_TOKEN=x ./scripts/seed-sandbox.sh`.

### The GitLab sandbox project (live)

With `SFCT_CODEHOST_BACKEND=gitlab` the same `./scripts/seed-sandbox.sh` seeds a GitLab project instead of a GitHub repo.
`GITLAB_PROJECT` names the project (the `group/name` path, required) and `GITLAB_URL` the server (default `https://gitlab.com`).
Both are read from the environment, then from `stacks/ticket-agent/.env`, and every request is built under that one project path.
The project is private and exists already: the script never creates it.

Give it a token that can act on that project only, and put it in `stacks/ticket-agent/.env` as `SFCT_GIT_TOKEN`.
Either kind works:

- A project access token on that project, with the `Maintainer` role and the `api` and `write_repository` scopes.
- A fine-grained personal access token scoped to that one project.
  GitLab refuses each call that lacks a permission with `insufficient_granular_scope`, which names it, so a missing one is easy to find.
  The set below was checked against the real sandbox project. The `Repository: Read` row was found by running the agent's digest step live, and the first token without it failed the run at Plan:

  | Permission | Actions | Used for |
  |---|---|---|
  | `Project` | Read | the seed reads the project and its `empty_repo` flag |
  | `Protected Branch` | Read, Create, Delete | the seed protects the default branch, and deletes a protection that lets someone push before it creates the right one (`Branch: Protect` and `Branch Rule` do not cover this API) |
  | `Code` | Read, Push | the first commit, and the runner's branch push |
  | `Repository` | Read | the repo digest the plan reads: the file tree and raw files (`Code: Read` does not cover these endpoints, and GitLab answers `insufficient_granular_scope`) |
  | `Branch` and `Commit` | Read, Create | branches and commits |
  | `Merge Request` | Create, Read, Update, Merge | the agent's merge request, and its read for the pipeline status |
  | `Work Item` | Create, Read, Update | the agent's merge request comments: GitLab treats them as work item notes, and `Note` does not cover them |

  The seed itself needs only the first four rows. Delete was not exercised live, because the sandbox branch was never protected loosely.

The deploy script fills `GITLAB_TOKEN` from it, as n8n's `GitLab Token` credential (header `PRIVATE-TOKEN`), when the code host is `gitlab`.
A global `url.<ssh url>.insteadOf` rewrite of `https://gitlab.com/` makes the first push go over SSH and not use the token, so a check of the token's push permission has to disable it (`GIT_CONFIG_GLOBAL=/dev/null`).

```bash
SFCT_CODEHOST_BACKEND=gitlab GITLAB_PROJECT=<group>/<name> ./scripts/seed-sandbox.sh
```

It does two things, each idempotent:

- When the project has no commits, it pushes the first commit, the same `seeds/sandbox-package/` as the GitHub sandbox.
- It protects the default branch so that nobody pushes to it and only Maintainers merge a merge request, so a leaked token cannot rewrite it.
  A branch that is protected that way is left alone, and one that lets someone push is protected again.

To run the agent with GitLab as the code host, give `stack.sh live up` the project: `SFCT_CODEHOST_BACKEND=gitlab GITLAB_PROJECT=<group>/<name> ./scripts/stack.sh live up`.
It clones and pushes over HTTPS as `oauth2` with the same `SFCT_GIT_TOKEN` (`SFCT_GIT_CLONE_URL` and `SFCT_GIT_USERNAME` are set for it).
There is one token setting, so `stack.sh` refuses a live GitLab code host with a GitHub tracker, because the tracker would be sent the GitLab token: add `SFCT_TRACKER_BACKEND=file`.
(A GitHub tracker with a GitLab code host works on the mock profile, which takes no token, and is what `check-ticket-agent.sh` runs as the mixed run.)
Without an account, `SFCT_CODEHOST_BACKEND=gitlab ./scripts/stack.sh mock up` runs the same workflows against the mock GitLab (`python/mock_apis/gitlab.py`, project `mock/sandbox`), and `./scripts/check-gitlab.sh` checks it.

No issues and no labels are seeded, because tickets and their state labels live in the tracker.
A refused write names the token scope or role that is missing.
On the real sandbox the seed was run twice (the second run created nothing), then a branch was pushed over HTTPS, a merge request opened and merged by the token, and a direct push to `main` was refused with `You are not allowed to push code to protected branches on this project`.
Against the mock service: `SFCT_CODEHOST_BACKEND=gitlab GITLAB_URL=http://localhost:8000/gitlab GITLAB_PROJECT=mock/sandbox SFCT_GIT_TOKEN=glpat-dummy SFCT_GIT_CLONE_URL=<bare repo> ./scripts/seed-sandbox.sh` (`python/tests/mock_apis/test_seed_sandbox.py` runs it).

### Local backends (no account)

The tracker and the code host can both run on this machine, with no GitHub account and no token.
With the `live` profile and a local Ollama that is the whole demo on one machine, and with `mock` it needs no GPU either.

```bash
SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh mock up
```

The ticket file, the repo, the checks and the isolation rules are in [python/local_backend/README.md](../../python/local_backend/README.md).

### The JIRA tracker (acli)

`SFCT_TRACKER_BACKEND=jira` takes tickets from JIRA through `acli` and never writes to JIRA.
`SFCT_TRACKER_BACKEND=jira ./scripts/stack.sh mock up` runs it with a fake `acli`, and `stack.sh live up` uses the owner's `acli` login.
The settings, the scope file, the read cache and what read-only rests on are in [python/jira_tracker/README.md](../../python/jira_tracker/README.md#setup-and-settings).

### Applying the JIRA backend to your own workspace

The recipe for pointing the tracker at another JIRA Cloud workspace is in [python/jira_tracker/README.md](../../python/jira_tracker/README.md#applying-the-jira-backend-to-your-own-workspace).

### Checks

`./scripts/check.sh` is the quick local gate for the Python and web code: `ruff format --check`, `ruff check` and `pytest` in `python/`, then `npm run fmt:check`, `npm run lint`, `tsc -b` and the unit tests in `web/`.
It does not start any stack, so run it before every push.
Fix formatting with `cd python && uv run ruff format && uv run ruff check --fix` and `cd web && npm run fmt`.

CI runs these same checks on every PR, see [ci.md](ci.md).

```bash
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1
./scripts/check-ticket-agent.sh     # mock profile: a run through both gates, rejection and change request, questions, a flaky merge request, the trace, cancel
./scripts/check-live.sh [--cancel]  # live profile: a real model makes a real pull request (see Live runs below)
./scripts/check-local-backends.sh   # file tracker + local code host: see Local backends above
./scripts/check-token-leak.sh        # mock profile: a run with a fake per-run Claude token, then a search of Temporal, n8n, logs, docker inspect, runner jobs, the MR body and ticket comments for it
./scripts/check-token-leak.sh --run <id> --finish   # the same search for the real token of a run at its MR gate, then again after it completes
```

`check-ports.sh` speaks only the neutral operations, so the same command is the bar for every backend (see [agents/adding-a-provider.md](adding-a-provider.md)).
Add `--branch <existing branch>` to include the pull request operations against a real code host, and `--mock-admin http://localhost:8000/_admin` on the mock profile for the rate-limit mapping.
It relabels the ticket it is given and puts it back as it found it, and leaves one marker comment that later runs update in place.
`check-ticket-agent.sh` resets the mock service to its seeds first, so it gives the same answer every time.

A run stops at the plan gate and the MR gate until a person acts in the web app (or posts to `/webhook/run-action`).
The Tracker and MR strip on the run page compares the ticket label and the pull request state with what the run expects, and `Reapply status` rewrites the label when someone changed it by hand.

The deploy script creates the `Integration Key` credential once and finds it again through the workflows that reference it.
To rotate the key, delete the credential and the workflows that reference it, then rerun the deploy script.
Alternatively, change the credential value in the n8n editor.
Deleting only the credential is not enough, because the script would still find the old id on the deployed workflows.
A failed first deploy can leave a duplicate credential, so delete the extras in the n8n editor.

### Mock LLM

The mock profile answers the plan call from the mock LLM (`mock-apis`, path `/llm`), with no model.
It has four modes, switched at runtime and set at startup by `SFCT_MOCK_LLM_MODE`:

| Mode    | Behaviour                                                                                          |
|---------|----------------------------------------------------------------------------------------------------|
| `fixed` | A canned plan that quotes the reviewer feedback and the answers (the default). Tests and scripts use it. A ticket labelled `sim:ambiguous` (BUG-404) gets `QUESTIONS` first, and a plan once it is answered. |
| `fail`  | Answers 500, so the LLM retry shows up.                                                            |
| `ask`   | Asks on every call that allows questions, so the round cap (2 rounds) is what forces the plan.     |
| `ask-always` | Asks even when told not to, like a model that ignores the protocol. The run still gets a plan, with a low confidence. |

```bash
curl -s localhost:8000/_admin/llm-mode                                  # current mode
curl -s -X POST localhost:8000/_admin/llm-mode -H 'Content-Type: application/json' -d '{"mode":"fail"}'
```

On the mock profile the implement step never calls a model: the `fake` harness applies a canned patch from `seeds/canned-patches/`.
Each mock ticket behaves in one of these ways, set by its `sim` value in `seeds/tickets.json` (a `sim:<name>` label on the issue):

| Sim | Behaviour |
|-----|-----------|
| `small` | Applies the canned patch for the ticket (`HOOK-102`, `BILL-203`, `AUTH-303`, `BUG-401`, `BUG-403`). |
| `medium` | No canned patch, so the run writes its plan to `agent-notes/<ticket>.md`. |
| `large` | The first implement job spends its whole allowance and stops, which shows Budget exceeded on any preset. The job after an Extend finishes the work. |
| `ambiguous` | The plan call asks questions first (see Mock LLM above). |
| `flaky-mr` | `POST /pulls` answers 500 once for each branch (`BILL-204`), so the Open MR step shows Retrying for about 3 seconds (the first retry interval) and then succeeds. |

The live profile runs Claude Code (`SFCT_HARNESS=claude_code`) against a local model for the implement step and calls the same model directly for the plan (`SFCT_MODEL_PLAN`, `SFCT_MODEL_IMPLEMENT`, default `ollama/gemma4:latest`).
`OLLAMA_CONTEXT_LENGTH` (32768) matters for both: the harness's first prompt is about 5k tokens, and Ollama's own default of 4096 makes the model answer without calling a tool.
The first plan call loads the model, so it can take close to a minute on a cold GPU.

A stock Ollama listens on `127.0.0.1` only, which a container cannot reach.
With `SFCT_OLLAMA=host` the `ollama-relay` service forwards the `docker0` address (`172.17.0.1`) to it, and containers reach it as `host.docker.internal`.
The Ollama on the host needs `OLLAMA_CONTEXT_LENGTH=32768` itself, because neither the plan call nor Claude Code can set a context per request (`ollama ps` shows the context a loaded model has).
`SFCT_OLLAMA_HOST_PORT` names its port when it is not 11434.
`./scripts/ollama-private.sh start` runs one with that context beside the host's own (see [The live pass loop](#the-live-pass-loop-reset-run-verify)).
If another relay already does that, set `SFCT_OLLAMA_RELAY=skip`.
If `docker0` has another address, set `SFCT_OLLAMA_RELAY_BIND` to it.

### Live runs

`./scripts/check-live.sh` starts a run on the first ready ticket of the sandbox repo (or `--ticket ID`), approves the plan, and checks the pull request, the model shown on each step, the tool-call trace, that no Edit or Write of the implement step was refused, the budget count and what GitHub holds (see [The live pass loop](#the-live-pass-loop-reset-run-verify)).
`--cancel` also cancels a second run while the agent is working, and checks that the harness process is gone within 10 seconds.
It needs a GPU and the sandbox token, and spends only local inference.
A run takes a few minutes on an RTX 5060 Ti with `gemma4:latest`.

A machine with no GPU runs the live profile through the stand-in dispatch host instead (see [Live runs with no GPU](#live-runs-with-no-gpu-the-stand-in-dispatch-host-and-your-claude-token)).
There `check-live.sh` accepts the `hc_dispatch` harness with a Claude model, and `--run ID` attaches to a run a person started with their own token: it makes every comparison against GitHub, approves the plan if the run waits for it and stops at the merge request gate.
`check-token-leak.sh --run ID --finish` approves that gate, and `check-live.sh --run ID` again checks what follows the approval.

The run page shows the model of each step and, for the implement step, a folded list of the agent's tool calls, each expandable to its arguments and its truncated output.
The runner keeps the full trace with the job for 24 hours after it finishes.
A run can be cancelled from the page at any time, and a cancelled run puts its ticket back to `ready`.

The product agent never runs on a Claude subscription.
`stack.sh up` refuses when `CLAUDE_CODE_OAUTH_TOKEN` is set in the shell or an env file, and the runner refuses to start a job when its environment holds one (a run start then answers `409 harness_refused` and the Start page says why).
A real Anthropic key is refused too, unless `SFCT_MODEL_IMPLEMENT` is an `anthropic/` model: that is the one way to run the agent on Claude (`SFCT_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5` and `ANTHROPIC_API_KEY` in `stacks/ticket-agent/.env`).
The harness process runs as its own user (uid 10002) and cannot read the runner's environment, where the git token is.

### Guardrails and the Dev drawer

Every model call goes through the inference gateway (`inference-gateway` in `stacks/ticket-agent`, published on `SFCT_GATEWAY_PORT`, default 8400).
It counts tokens per job in a ledger, refuses a call whose job has spent its allowance, and refuses calls while the last minute holds `tpm_limit` tokens (the shared limit).
n8n's `int-llm-plan` and the harness runner both reach models only through it, so the runner holds no model key and no Ollama address.
`SFCT_INFERENCE_TPM_LIMIT` and `SFCT_INFERENCE_MAX_CONCURRENT` in `stacks/ticket-agent/.env` set the limit and the number of calls that may run at once (default 1 on local inference).
`SFCT_METRICS_RETENTION_DAYS` (default 30) is how many days the gateway keeps ledger rows: it deletes older ones at start-up and then daily, and `GET /usage/calls` lists the rest in pages.
The wrapper reads the same setting for its metrics index: at start-up and then daily it deletes runs, step rows, tool use, hourly rollups and Claude-other rows older than that (host samples keep the smaller of it and 14 days), and logs the deleted count.
On the first of each month it first writes the month just ended to `snapshots/` beside the metrics database (`metrics-snapshot-<YYYY-MM>.json` and `.md`), which the prune never deletes, and holds that month's rows until the snapshot exists. `GET /metrics/snapshots/latest` returns the newest.
`SFCT_RATE_CAP_PER_HOUR` (default 5) caps run starts an hour, and `SFCT_MIN_LLM_TOKENS` is the smallest allowance a model call may start with.

`SFCT_CI_WAIT_S` (default 0, off) turns on the Watch CI step after the merge request opens.
The step polls the code host's `get_mr` every `SFCT_CI_POLL_S` seconds (default 30) for up to `SFCT_CI_WAIT_S` seconds.
A failing pipeline sends the run back to implement with the failing checks as feedback, at most `SFCT_CI_FIX_ATTEMPTS` times (default 2).
`./scripts/check-ci-watch.sh` runs this against the mock GitLab, with `SFCT_CI_WAIT_S=120 SFCT_CI_POLL_S=2` on the stack, on either mock code host (`SFCT_CODEHOST_BACKEND=gitlab` for GitLab).

What each guardrail looks like on the run page:

- **Budget exceeded**: a step spent its phase allowance.
  The run keeps what it finished, and Extend (default one more phase allowance) or Cancel are the only ways on.
- **Pause**: asked for while the run works, taken at the next step boundary (the step in flight finishes first).
  Resume continues it.
  A run paused by the shared limit says so, and its Resume unlocks when the window has room.
- **Retrying**: a flaky tracker or code host shows the attempt, the limit, the last error and the next try, instead of hiding it.
  After 5 attempts the run fails with that step and message.
- **Worker offline**: runs are safe in Temporal, the page and the banner say so, the run list shows them as `Offline` with an unknown spend, and starting a run answers 503.
  It is noticed within about 75 seconds of the worker stopping.

The Dev drawer (the `Dev` button in the header) makes each one happen on demand.
The inference limit works on both profiles.
Failure injection (a target, a mode such as `503` or `timeout`, the next N calls or until cleared), latency sliders and Reset data are mock-only, and the Dev API answers `404 mock_only` for them on live.
Reset data refuses with `409 runs_active` while a run is going, and Reset anyway forces it.
The same calls are webhooks: `dev/config`, `dev/failures`, `dev/latency`, `dev/llm-limit` and `dev/reset`.

#### Checking the guardrails locally

`./scripts/check-guardrails.sh` shows each of them end to end on the mock profile, through n8n, the way the Dev drawer does (44 checks).
It is not part of CI, because it takes about 4.5 minutes, stops the worker for a while and brings the stack up again twice.
Run it before pushing a change to the workflow (`python/ticket_agent`), the gateway (`python/inference_gateway`), the budget or retry code, or the `api-dev-*` workflows.

```bash
SFCT_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
./scripts/check-guardrails.sh
```

- It starts 14 runs, so the stack needs the raised run-start cap, and the script stops at once with a fix when fewer than 20 starts are left this hour. Use `SFCT_RATE_CAP_PER_HOUR=200` to run it more than twice an hour.
- It runs alone on a fresh stack, and it does not depend on what an earlier script left: it cancels every open run first.
  Whatever happens, it clears the injected failures and latency, restores the limits, starts the worker if it stopped it, puts the cap back and cancels the runs it started.
- `--skip-offline` leaves out the section that stops the worker (about 90 s of the total).
- On an isolated copy, run it with the same environment the stack was started with (the section below).

### The live pass loop: reset, run, verify

Three scripts make a live test repeatable on the sandbox repo.
Each writes only to the repo named by `SFCT_GITHUB_REPO`, reads the token from the gitignored `.env` and never prints it.

```bash
./scripts/reset-sandbox.sh --dry-run   # what it would change
./scripts/reset-sandbox.sh             # back to the seeded state
./scripts/verify-sandbox.sh 6          # what GitHub holds for issue #6
./scripts/live-pass.sh --ticket BUG-403
./scripts/live-pass.sh --ticket BUG-404 --answer
```

- **Reset.**
  Every ticket goes back to open with `agent:ready` and no other `agent:*` label, the comments of the agent are deleted, the open pull requests from an `agent/*` branch are closed and every `agent/*` branch is deleted.
  The agent's comments are the ones with its hidden marker `<!-- ticket-agent run=... kind=... -->`, so a comment of a person stays.
  It never edits a title or a body, never touches `main` (it only warns when `main` moved), prints the repo it works on, refuses `--repo owner/name` when that is not `SFCT_GITHUB_REPO`, and a second run finds nothing to do.
- **Verify.**
  `verify-sandbox.sh <issue>` reads the ticket from the GitHub API, independent of the app: state, labels, the agent's comments, the pull requests from `agent/*` branches that carry the ticket (branch, commits, files changed, and whether the issue's timeline shows the pull request).
  `--json` prints the same as one object.
  Compare it with the run page and with `gh-axi issue view 6 --comments -R AndoNorth/ai-atm-sandbox` and `gh-axi pr view <n> -R AndoNorth/ai-atm-sandbox`.
- **Live pass.**
  `live-pass.sh` starts a private Ollama, resets, brings the live stacks up, runs `check-live.sh` on each ticket (it starts the run through the product's API, approves both gates, and at each gate compares the label, the pull request, its files and the result comment with GitHub), prints GitHub before and after, and resets again.
  A run of the pass that is not finished, such as one a failed check left at a gate, is cancelled before that reset, so the next pass on its ticket is not refused as `ticket_busy`.
  `--keep` leaves the sandbox and such a run as they ended, to look at them, and `--down` stops the stacks.
  A ticket that makes the agent ask questions (BUG-404) waits for a person to answer on the run page, or with `--answer` the script answers every question with `SFCT_ANSWER_TEXT` and checks the plan mentions `SFCT_ANSWER_KEYWORD`.
  A run takes several minutes, and BUG-404 with its second plan call takes a few more.
- **The private Ollama.**
  The host's Ollama defaults to a context of 4096, which makes the model answer without seeing the task, and the harness cannot set a context per request.
  `./scripts/ollama-private.sh start|stop|status` runs a second Ollama on `127.0.0.1:11500` with `OLLAMA_CONTEXT_LENGTH=32768` on the same model files, and `live-pass.sh` uses it as `SFCT_OLLAMA=host SFCT_OLLAMA_HOST_PORT=11500`.
  It never touches port 11434, and `stop` ends only the process `start` made.
  With `--host-ollama` the pass uses the host's Ollama as it is.

### Live runs with no GPU: the stand-in dispatch host and your Claude token

The live profile also runs on a machine with no GPU, with the real `claude` of the runner image on the stand-in dispatch host (the same host as `SFCT_MOCK_DISPATCH_KEY` starts on the mock profile) and a Claude model.
It spends the Claude token of the person who starts the run, pasted on the Start page or read by `--claude-token-file` from a private file of its own, and never an API key or a subscription token in a stack's env file.

```bash
./scripts/live-pass.sh --stand-in --ticket BUG-403 --down     # SFCT_MODEL_PLAN and SFCT_MODEL_IMPLEMENT default to anthropic/claude-haiku-5-5
```

- `stack.sh live up` accepts `SFCT_MOCK_DISPATCH_KEY` on the live profile only with `SFCT_DISPATCH_CLAUDE=real`, so the fake claude never writes to a real repo.
  When neither model is an `ollama/` one it starts the stacks without the compose `ollama` and `ollama-pull` services, and without the GPU file.
- The pass resets the sandbox, brings the stacks up, shows #N as GitHub holds it, then waits (`SFCT_HUMAN_WAIT_S`, default 900 s) for a run on that ticket that carries a token of its own.
  The person opens the Start page, pastes the token, picks the ticket, Haiku 5.5, low effort and the 200k preset, and starts the run.
  Through `run.sh sandbox script -- --stand-in` the Start page is the web app the skill starts on its own port.
  Run directly, `live-pass.sh` has no web app of its own: it prints the command that starts one against the stack (`cd web && SFCT_N8N_PROXY=<the stack's n8n> vp dev`), unless `SFCT_START_PAGE_URL` names one.
- It then runs `check-live.sh --run ID`, `check-token-leak.sh --run ID --finish` and `check-live.sh --run ID` again.
  On the live profile the leak check also searches the real repo's pull requests and the ticket's comments, with the sandbox token.
  `--run ID` of `live-pass.sh` names a run that is already started.
  `--claude-token-file FILE` starts the run with the token in a mode-0600 file instead (a `CLAUDE_SUB_TOKEN=` line, read once and never printed), with the same calls the Start page makes.
- The ambient OAuth refusal stays: a `CLAUDE_CODE_OAUTH_TOKEN` in the shell or an env file stops `stack.sh up`, and the sandbox doctor fails on it.

### Dogfood: this repo's own issue through the factory

`live-pass.sh --dogfood --ticket N` runs one issue of `AndoNorth/agent-lab` (the repo named by `SFCT_GITHUB_REPO`) on the same stand-in route, with the target `agent-lab`.
It resets and seeds nothing and leaves the pull request open for a person to merge or close.

```bash
./scripts/create-agent-labels.sh                       # once; leaves labels that exist alone
./scripts/doctor-dogfood.sh --ticket N --claude-token-file ~/.config/agent-lab/claude.env
./scripts/live-pass.sh --dogfood --ticket N --claude-token-file ~/.config/agent-lab/claude.env --hold-plan --workdir python --down
./scripts/live-pass.sh --dogfood --rehearse --down     # the same pass on the mock profile, no account and no token (add --claude-token-file for the real claude on Haiku)
```

- The git token is a one-repo token in `~/.config/agent-lab/dogfood.env` (`SFCT_GIT_TOKEN=`, mode 600), or `--git-token-file`. It is read in the process and never printed. `create-agent-labels.sh` and `doctor-dogfood.sh` default to the same repo and file, so the commands above need no environment.
- `stack.sh live up` takes `SFCT_TARGETS_HOST_FILE=workspaces/agent-lab/targets.yaml` and refuses when that file names a project other than `SFCT_GITHUB_REPO`.
- The dispatched session is told the target's `verify` commands and may run exactly those. Only plain commands, optionally after one `cd <dir> &&`, can be approved, so a job whose command has a pipe, a redirect or a second `cd` fails before a session starts. With `--workdir`, only the commands whose folder is that folder, inside it or above it are given, because the rest of the repo is not in the session's workspace.
- `--hold-plan` prints the plan and waits for a person to approve it, so the plan can be checked against the issue's acceptance criteria first.
- The run keeps the engine's CI fix loop: a red check goes back to implement up to `SFCT_CI_FIX_ATTEMPTS` (2) times, each round another Haiku session, and `check-live.sh` waits long enough for those rounds.
- After the run: the leak check also searches the pull request and the issue's comments, and `verify-dogfood.sh --wait-ci` reads the pull request's title and its Actions runs through the Actions API.
- `--rehearse` seeds the local code host from this checkout's HEAD (`SFCT_LOCAL_GIT_SEED=head` on `stack.sh`) and runs one ticket on the file tracker with the fake claude. With `--claude-token-file FILE` it runs the real claude on Haiku 5.5 at low effort and the 200k preset instead, spends that token once, and prints the tokens spent, so the count is known before the public run.

An isolated copy (below) works with these scripts as given, after exporting the variables of that section.
Its n8n has no owner at first: `stack.sh` creates one on the first `up` and keeps the API key in `stacks/.n8n-api-key<suffix>`, which the scripts read when `SFCT_STACK_SUFFIX` is set.
To look at a run page of the copy, `cd web && SFCT_N8N_PROXY=http://localhost:15678 vp dev --port 15173`.
`chrome-devtools-axi` needs a Chrome binary: `CHROME_DEVTOOLS_AXI_EXECUTABLE_PATH=~/.cache/ms-playwright/chromium-*/chrome-linux64/chrome` uses the Playwright one.

### Running a second copy

`SFCT_STACK_SUFFIX=-x` runs an isolated copy beside a running one: project names, networks and the stack-state file get the suffix, and Traefik is left out.
Set every port too, and point the scripts at it:

```bash
export SFCT_STACK_SUFFIX=-x SFCT_N8N_HOST_PORT=15678 SFCT_TEMPORAL_PORT=17233 SFCT_TEMPORAL_UI_PORT=18233 SFCT_WRAPPER_PORT=18100 SFCT_MOCK_APIS_PORT=18000 SFCT_LOCAL_BACKEND_PORT=18300 SFCT_GATEWAY_PORT=18400
export SFCT_N8N_URL=http://localhost:15678 SFCT_MOCK_ADMIN_DIRECT_URL=http://localhost:18000/_admin SFCT_GATEWAY_DIRECT_URL=http://localhost:18400
./scripts/stack.sh mock up
```

`./scripts/stack.sh mock down` with the same variables stops the copy and removes its network, which `up` created.
Each network holds a subnet of Docker's address pools, so copies left up or stopped without `down` keep theirs, and enough of them stop a new copy from starting.
`down` keeps the copy's volumes and the images `up` built for it (`ticket-agent-<suffix>-wrapper` and the rest), and `up` records the checkout they belong to on one more volume, `agent-lab-checkout<suffix>`, which `down` keeps too.
Once that checkout is deleted, the verify skill's `prune-stale.sh` removes a `-v<6 hex>` copy's volumes and images with it.

### Known limits of this slice

- The GitHub backend does not use ETags, because the polling (one run-sync per open run page, every 20s) is far under the rate limit.
- A marker comment is found among the first 100 comments of an issue or pull request, with no `since` filter.
- The plan call's timeout inside `int-llm-plan` is a fixed 300s, not derived from the activity timeout.
- The `ticket_busy` guard looks at the runs the wrapper can see, so it is a best effort and not a lock.
- `stack.sh` counts the runs that are not finished from the wrapper's `GET /runs/active`. Runs it cannot read while the worker is offline are not counted.
- A run is COMPLETED only with its pull request still open, as the spec requires.

### Migrating from an earlier slice

Slice 4 changes the workflow input and the activities (a neutral ticket, an implement job, an `mr` result), so Temporal cannot replay a run that was open before it.
There is no migration.
Finish or terminate the open runs, then `stack.sh` recreates the Temporal volume when the profile or backend changes (or run `docker compose -f stacks/temporal/compose.yaml down -v`).
The `int-jira-*` workflows are gone (the JIRA tracker is now the `jira-tracker` service, see [The JIRA tracker](#the-jira-tracker-acli)), and so is `int-llm-implement`.

### Migrating from slice 4 to the real harness

The budget presets are renamed `100k`, `200k` and `400k` (a 10 and 90 split), the wrapper joins `agent-net`, and the runner starts as root to hand the harness to its own user, so rebuild the images (`stack.sh` does).
The live profile now defaults to `SFCT_HARNESS=claude_code` and `ollama/gemma4:latest`.
Finish or cancel the runs that are open first, because a run's workflow input changed again.

## 4. Web app

```bash
cd web
vp install
vp dev             # http://localhost:5173, proxies /webhook to http://localhost (SFCT_N8N_PROXY=<url> to change)
vp test run
```

The `Runs` link in the header opens the run list (`/runs`): every open run and the 50 most recent, with a state filter (`Needs you`, `Running`, `Paused`, `Completed`, `Failed`, `Cancelled`, and `Offline` while the worker is down).
A run waiting at a gate is found and reopened there after the tab was closed.
The Start page shows the run state per ticket: a ticket with an open run (going, waiting, paused or failed) is listed with its state and an `Open run` link, and is not offered for a new run.
The `Board` link opens the board (`/board`, where each card carries the actions of its state) and shows how many runs wait on you. The `Resources` link opens `/resources`, the flow and cost view with its window selector, and the strip of four tiles on the board links to it. The `Runs` link shows the count of open runs, and a run page has a `Start > Runs > ticket` breadcrumb.
Below 720 px the layout is one column: the action panel comes first, the steps fold into a one-line summary, Pause and Cancel stay in a bar at the bottom of the window, and the Dev drawer is full screen.
Both themes follow the system colour mode until the header button picks one.
To show the app to someone, follow [demo-script.md](demo-script.md).

## Nix dev shell (optional)

A nix flake gives the Python and web code a pinned toolchain and git hooks.
It is optional: CI and `./scripts/check.sh` work without it, and the Docker stacks never need it.
Needs [nix](https://nixos.org/download) with flakes and [direnv](https://direnv.net).

```bash
direnv allow                  # once per checkout or worktree, loads the shell on cd and unloads it on leaving
nix develop                   # the same shell without direnv
(cd python && uv sync) && (cd web && npm ci)    # once per checkout, as without nix
```

The shell has Python 3.12, `uv`, Node 24 (what CI's `setup-vp` resolves as the latest LTS), `ruff` and `prek`.
`uv` never downloads its own Python here.
`.envrc` puts `python/.venv/bin` and `web/node_modules/.bin` first on `PATH`, so `ruff`, `pytest`, `vp` and `tsc` are the versions locked by `uv.lock` and `package-lock.json`, the ones CI uses.
The flake's own `ruff` is only the fallback before `uv sync`, and it can be older than the locked one.
`.envrc` loads no env files: the stack env files (`stacks/*/.env`) belong to Docker Compose.

Entering the shell links `.pre-commit-config.yaml` (gitignored) into the checkout and installs the hooks into the repository's shared hooks directory.
Every worktree gets the hooks, and a worktree that never entered the shell skips them without blocking anything.
Enter the shell once per worktree, which is one `direnv allow`.

| Stage | Hooks | Time |
|---|---|---|
| pre-commit | `ruff format`, `ruff check` on staged `python/` files, `vp fmt`, `vp lint` on staged `web/` files, trailing whitespace, merge conflict markers, files over 500 KB | about 1 s |
| pre-push | `./scripts/check.sh`: the whole quick gate, so a push cannot carry a failing check | about 85 s, 75 s of it the Python tests |

The formatters fix the file and fail the commit, so stage the result and commit again.
The hooks use the same tools and config as `check.sh` (`uv run --frozen ruff`, the project's `vp`), and need `uv sync` and `npm ci` done once.

The shell also runs `scripts/install-hooks.sh`, which registers the verify-owed hooks (a note at commit, a check at push) as git config beside prek's.
A clone without nix runs `./scripts/install-hooks.sh` once.
The push check stops a branch that owes a `verify-sfct-*` run (web and dispatch with screenshots, workflow and the rest) until a passing run covers it, and a branch whose diagram exports are stale until they are regenerated and committed; sandbox owed is only reported, since it needs the owner's machine. `scripts/verify-owed.sh` says what is owed, and `SKIP=verify-owed git push` pushes unproven on purpose.
Branches named `tmp/*` are never stopped.

In an emergency skip them: `git commit --no-verify`, `git push --no-verify`, or `SKIP=check git push` for one hook (ids: `ruff-format`, `ruff-check`, `vp-fmt`, `vp-lint`, `check`).
Run every pre-commit hook on the whole tree with `prek run --all-files`.

## MCP Setup

Two servers in `.mcp.json` (committed, no secrets), pre-approved by `.claude/settings.json`.
Secrets come from the `env` block of `.claude/settings.local.json` (gitignored).

| Server          | What it is                                                                   | Secret          |
|-----------------|------------------------------------------------------------------------------|-----------------|
| `n8n-mcp`       | n8n's built-in instance MCP server (find, read, run workflows)               | `N8N_MCP_TOKEN` |
| `n8n-community` | [czlonkowski/n8n-mcp](https://github.com/czlonkowski/n8n-mcp) via `npx`       | `N8N_API_KEY`   |

1. In n8n, **Settings → Instance-level MCP**: enable MCP access and copy the token.
2. Optional, for `n8n_*` management tools: **Settings → n8n API**, create a key.
   Without it `n8n-community` still serves node docs, templates and validation.
3. Create `.claude/settings.local.json`:

   ```json
   {
     "env": {
       "N8N_MCP_TOKEN": "<token only, no Bearer prefix>",
       "N8N_API_KEY": "<optional REST API key>"
     }
   }
   ```

4. Restart Claude Code.

The skills in `.claude/skills/` use the `n8n-community` tool names (`n8n_*`).
Use `n8n-mcp` to find, read and run workflows (it cannot build them), `n8n-community` to build and change them, for node docs and for autofix.

Step-by-step agent setup, a smoke test script and troubleshooting are in [agent-setup.md](agent-setup.md).

## Ready check

```bash
curl -s http://localhost:5678/healthz                   # {"status":"ok"}
docker compose -f stacks/temporal/compose.yaml exec -T temporal \
  temporal operator cluster health --address localhost:7233   # SERVING
claude mcp list | grep n8n                              # both: Connected
./scripts/check-ticket-agent.sh                         # All checks passed (mock profile).
```

## Daily commands

```bash
docker compose -f stacks/n8n/compose.yaml logs -f n8n   # follow n8n logs
./scripts/export-workflows.sh                           # n8n -> workflows/
./scripts/import-workflows.sh                           # workflows/ -> n8n
```

Do not use export or import for the ticket-agent workflows (`api-*`, `lib-*`, `backends/**/int-*`).
Export writes `<id>.json` files with resolved ids next to the placeholder files.
Import would load the `__CRED_INTEGRATION_KEY__` and `__CRED_GITHUB_TOKEN__` placeholder files as broken duplicates.
Copy editor changes back into `workflows/*.json` by hand, with the placeholders restored, and deploy with `./scripts/deploy-workflows.sh`.

## Gotchas

**`http://localhost/` returns 404 but `:5678` works.**
Traefik cannot read the Docker socket.
`traefik:v3.0` is rejected by Docker 29 ("client version 1.24 is too old"), so the stack uses `traefik:v3.6`.
Check `docker compose -f stacks/n8n/compose.yaml logs traefik`.

**`n8n-mcp` shows `Failed to connect ... HTTP 401`.**
`N8N_MCP_TOKEN` is missing or wrong.
Claude Code reads `settings.local.json` `env` at startup, so restart it after editing.
A `Missing environment variables` warning in `claude mcp list` confirms the variable is unset.

**Volumes disappeared after moving or renaming a stack directory.**
Compose derives the project name from the directory.
The n8n stack pins `name: n8n-compose` to keep its existing volumes.
Do not remove that line without migrating the data.

**Temporal exits with `unable to open database file`.**
The image runs as the non-root `temporal` user.
The data volume must mount over `/home/temporal`, which the image owns; a fresh volume mounted elsewhere is root-owned.
Recreate with `down -v` after fixing the mount.

## Cleanup

```bash
docker compose -f stacks/n8n/compose.yaml down        # keeps data
docker compose -f stacks/temporal/compose.yaml down   # keeps data
# down -v wipes that stack's volumes (n8n: accounts, workflows, credentials)
```

## Env names

A name in a compose file, script or `.env` is either ours or an external tool's.
This repository owns only the variables it introduced, each named `SFCT_<NAME>`.
It never owns a name that a tool or platform defines, because the tool may change it.
These keep their own name, because the tool reads them: `ANTHROPIC_*` and `CLAUDE_*` (the Anthropic API and Claude Code), `OLLAMA_*` (the Ollama server), `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` (the postgres image), `POSTGRES_NON_ROOT_USER` and `POSTGRES_NON_ROOT_PASSWORD` (the n8n-hosting database setup that `stacks/n8n/init-data.sh` reads), `DOMAIN_NAME`, `SUBDOMAIN` and `SSL_EMAIL` (the n8n-hosting domain settings), `GITHUB_API_URL` (also set by GitHub Actions), `GITLAB_URL` and `GITLAB_PROJECT` (the GitLab seed and the GitLab backend read them), `N8N_ENCRYPTION_KEY`, `N8N_API_KEY`, `N8N_MCP_TOKEN`, `GENERIC_TIMEZONE` and the other settings n8n reads, and `TEMPORAL_ADDRESS` (the Temporal SDK).
Where our own setting feeds one of them, compose maps it: `SFCT_OLLAMA_CONTEXT_LENGTH` becomes `OLLAMA_CONTEXT_LENGTH` in the `ollama` service.

One token setting feeds the code host: `SFCT_GIT_TOKEN`, in `stacks/ticket-agent/.env`.
`SFCT_CODEHOST_BACKEND` decides which tool variable it fills, in `export_git_tool_token` (`scripts/lib/env-names.sh`), which `scripts/deploy-workflows.sh` calls:

| `SFCT_CODEHOST_BACKEND` | Tool variable filled from `SFCT_GIT_TOKEN` |
|---|---|
| `github` (default) | `GITHUB_TOKEN`, written into n8n's `GitHub Token` credential |
| `gitlab` | `GITLAB_TOKEN`, written into n8n's `GitLab Token` credential |

The runner reads `SFCT_GIT_TOKEN` directly.
No other file sets `GITHUB_TOKEN` or `GITLAB_TOKEN`, and `check-env-names.sh` fails when one does.
Only one tracker and one code host are active at a time, so one token is enough.

Migrating an existing checkout is one command, which renames the working-title prefix to `SFCT_` in your env files (a hard cutover with no dual read), prefixes any older unprefixed names, restores the names that a tool defines, folds the token names into `SFCT_GIT_TOKEN` and in the `env` block of `.claude/settings.local.json` (restart Claude Code after it):

```bash
./scripts/migrate-env-names.sh stacks/n8n/.env stacks/ticket-agent/.env .claude/settings.local.json
```

`stack.sh` and every script that talks to n8n refuse to start while an old name is set in the shell or in one of those files, and name the replacement.
`./scripts/check-env-names.sh` (part of `scripts/check.sh`, so the git hooks run it; CI has no separate job for it) allows the standard tool names above and fails on an unprefixed variable that this repository introduced.

The JIRA label `aiatm-sandbox` keeps its name: it is a label on tickets in the tracker, not a name this repository owns, so renaming it is a tracker change that a person makes.
