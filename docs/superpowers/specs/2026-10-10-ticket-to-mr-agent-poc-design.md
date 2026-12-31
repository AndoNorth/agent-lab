---
status: draft
date: 2026-10-10
updated: 2026-10-17
issues: [2, 3, 4, 13, 14, 26]
scope: [web, n8n, temporal, python, github, gitlab, jira, compose]
---

# Ticket-to-MR agent PoC (n8n + Temporal + web app)

## Problem

The repo has n8n workflows, a Temporal dev server and a web app that drive a run through two human gates.
Slices 1 and 2 proved the layering, but every outer system is a stand-in: the tickets are seeded rows in a mock JIRA, the merge request is a canned URL, and the "agent" is one chat completion that returns text.
Nothing in the PoC can show that agent automation produces real work.
The goal is now a working end-to-end workflow: a user selects a ticket in the web UI, a real model does the work, and a merge request is ready on GitHub when the run ends.
Inference may be local, but it must be real, and the whole system must deploy with `docker compose`.
The PoC must also stay swappable: the model, the issue tracker and the code host are each chosen by configuration, so GitHub, GitLab, JIRA, a local file, a local model and Claude can replace one another without touching the run logic.
GitHub and a local Ollama model come first only because they are the cheapest to test.

## Goals

- A run started from the web UI on a real GitHub issue ends with a real pull request on a sandbox repo, with real inference.
  Inference is a local Ollama model by default.
  Claude Haiku is one config value away (`SFCT_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5`), and becomes the default only if the spike shows no local model can do the edit (O3).
- Every service deploys with `docker compose`, in two profiles: `live` (real GitHub, real Ollama) and `mock` (everything outside the system faked, for tests and failure injection).
  The SPA is the one exception: it runs on the host with the Vite dev server, because serving it in production is a non-goal.
- On the run page the user sees the run state, the ticket status in the tracker and the state of the merge request, and sees at once when they disagree.
- The model, the issue tracker, the code host and the agent harness are providers chosen by configuration, in the manner of Sandcastle's agent and sandbox providers.
  Trackers: GitHub issues, JIRA, or a local json or yaml file.
  Code hosts: GitHub, GitLab, or a local bare repo.
  Models: a local Ollama model or Claude, as a `provider/model` string.
  Moving between them changes configuration and, for the n8n-hosted backends, the deployed workflows, with no change to the web app, wrapper, Temporal workflow or activities.
- The implement step is done by a tool-using coding agent working in a repository checkout inside a container.
  The harness is a provider too: `fake`, `local` (Claude Code on a local Ollama model) or `claude_code` (Claude Code on Claude through an API key), with `SFCT_HARNESS` and `SFCT_MODEL_IMPLEMENT` as the default and the user picking the pair for each run (see Agent process).
- The run keeps the plan gate and the MR gate with free-text feedback, and adds a clarifying-questions state with a prompt box that works with any model.
- Guardrails hold on local inference: token budgets from real usage counts, a run-rate cap, a shared inference rate limit, retries, pause and cancel.
- A run waiting at a gate or for an answer survives closing the browser and restarting the worker.

## Success

The PoC is done when one demo can be repeated by someone other than the author:

1. `live` profile up, sandbox repo seeded, a small seeded issue labelled `agent:ready` appears on the Start page.
2. The user starts a run, approves the plan, and the run reaches the MR gate.
3. A pull request exists on the sandbox repo from branch `agent/<ticket_id>-<suffix>`, with a non-empty diff, a body that links the issue, and the label `agent:in-review` on the issue.
4. The user approves the MR, the run is `COMPLETED`, the issue shows `agent:done` and a comment with the PR link, and the PR is open and unmerged.
5. The run page showed the tracker status and PR state matching the run state throughout.

Once slices 9 to 11 land, the same demo also passes with the tracker, code host or model changed by configuration alone.
A file tracker with a local bare repo and Ollama runs with no network once the model is pulled, and GitLab or JIRA can replace GitHub.

Whether the diff is correct is recorded and not required for every run.
Small local models can fail real edits, so acceptance is the pipeline on one small seeded issue with the default model (a local model unless the spike finds none that clears the bar, O3), plus the same pipeline on a `mock` profile run that needs no GPU and no network.

## Non-Goals

- Building every provider before the first demo.
  GitHub, Ollama and Claude Code come first (slices 4 and 5), and the file tracker, GitLab and JIRA are separate slices (9 to 11) that depend only on slice 4.
- A plugin registry with discovery or dynamic loading.
  A provider is a module or an HTTP service selected by one config value.
- Making a provider built in because someone asked.
  A built-in provider has to clear the bar in Providers, and anything else uses the extension point.
- Picking up issues by itself (a poller or a GitHub webhook).
  A person starts every run from the UI.
- Merging the pull request.
  Approving the MR means the human accepts the result, and the PR stays open.
- Authentication or multi-user support.
  The PoC is local and single-user.
- Production serving of the SPA, TLS, or deployment outside the local compose stacks.
  Authentication is also absent, so the stacks bind `127.0.0.1` and the PoC must not be exposed.
- A separate dollar cost cap.
  Tokens are enforced, and cost is a derived display value.
- Rerunning a run from the start with the same inputs.
  A failed run restarts from its failed step (see Agent process), and anything else starts a new run.
- Push updates (SSE or WebSocket).
  The UI polls.
- Per-user rate caps, and more than one repo per deployment.
- Sending messages to a running agent.
  The user talks to the agent at gates and in answers to questions, not mid-step.
- Guaranteeing that a small local model writes a correct change.
  Seeded issues stay small for that reason.

## Architecture / Design

### Layers and boundaries

```
Web app (React SPA, Vite dev server :5173, proxies /webhook -> :80)
  |  HTTP
  v
n8n "API" workflows               thin: validate, map, respond, join tracker and MR state
  |  HTTP
  v
Python wrapper (FastAPI)          start / update / query Temporal
  |  gRPC
  v
Temporal  <-->  Python worker     workflows + activities
                  |
      +-----------+------------------------------+
      | HTTP                                     | HTTP: start, poll, cancel a job
      v                                          v
n8n "integration" workflows                 agent-runner        workspace, harness,
  tracker and code host ports,                |        |        git clone, commit, push
  plan LLM call                               | git    | model calls
      |                |                      v        v
      | HTTP           | model call      Git remote   inference-gateway   token ledger, limits
      v                +---------------> (GitHub or        |
GitHub REST API (live)                     local bare)      v
mock-apis, GitHub shapes (mock)                      Ollama (live) | Anthropic API (Haiku) | mock LLM (mock)
```

| Layer | Owns | Does not own |
|---|---|---|
| Web app | Rendering, polling, user actions | Any run logic |
| n8n API workflows | Web-facing endpoints, input validation, response shaping, joining run state with tracker and MR state | Business logic |
| Wrapper | Mapping HTTP to Temporal start, update and query, the run-start cap | Run state |
| Temporal run workflow | Run state machine, gates, questions, retries, budgets, pause and cancel | Knowing any external API |
| Activities | One external action each, error classification | Decisions |
| n8n integration workflows | The tracker and code host ports, the plan LLM call, their credentials | Run state |
| Agent runner | A disposable workspace per job, the harness process, git clone, commit and push | Run state, the issue tracker, the MR |
| Inference gateway | Token ledger, budget and rate enforcement for every model call | Run state |
| Local backend (opt-in) | The file tracker and the local code host, answering the same port contract as n8n | Run state, anything outside its file and bare repo |
| Mock apis (`mock` profile) | GitHub-shaped issues and pull requests (GitLab and JIRA shapes from slices 10 and 11), a mock LLM, failure injection | Anything n8n or Temporal related |

### Providers

Four things are swappable, and each is chosen by one configuration value, not by code.
Each follows one pattern, borrowed from Sandcastle's `AgentProvider` and `SandboxProvider`: an interface, a short list of built-in providers, an extension point for anything else, and a written bar a provider must clear to become a built-in.

| Provider kind | Setting | Built in | Extension point |
|---|---|---|---|
| Tracker | `SFCT_TRACKER_BACKEND` | `github`, `file` (json or yaml), `jira` | Any HTTP service that implements the tracker operations, named by `SFCT_TRACKER_BASE_URL` |
| Code host | `SFCT_CODEHOST_BACKEND` | `github`, `gitlab`, `local` (a bare repo) | Any HTTP service that implements the code host operations, named by `SFCT_CODEHOST_BASE_URL` |
| Agent harness | `SFCT_HARNESS` (the default, the user picks per run) | `fake`, `claude_code`, `local` (planned, not built yet), `tool_loop` (reserved) | A Python class that implements the adapter contract, named as `SFCT_HARNESS=module:factory` |
| Model | `SFCT_MODEL_PLAN` and `SFCT_MODEL_IMPLEMENT`, each `provider/model` | `ollama/<tag>`, `anthropic/<id>`, `mock/<name>` | A row in the gateway's provider table (a base URL and an optional key variable) for any server that speaks the Anthropic Messages shape |

Rules that keep it one pattern and not four special cases:

- The interface is the contract already in this spec: the neutral shapes and operations for the tracker and the code host, the adapter contract in The implement step for the harness, and the Messages API for the model.
  Nothing provider specific crosses it, so the web app, wrapper, Temporal workflow and activities never learn which provider is in use.
- The tracker, code host and model providers are read at deploy time from the compose env.
  A swap is an env change and a restart.
  The harness and the model are also chosen per run, from a short list (see Agent process).
- The four kinds are independent, so any combination works.
- A provider is built in only if it clears the bar, which is written down in `docs/guides/adding-a-provider.md` (slice 4), after Sandcastle's `docs/agents/adding-an-agent-provider.md`:
  - Tracker or code host: it passes `scripts/check-ports.sh` (the rate-limit assertion only where failures can be injected), maps its failures to the integration error contract, and takes its configuration from env only.
  - Harness: a non-interactive run mode, a prompt through stdin or a file, a tool allow-list so it never waits on a permission prompt, authentication through the environment, and a machine readable result with token usage.
    It passes the adapter contract test that `fake` already passes.
  - Model: it speaks the Anthropic Messages shape (or is wrapped to), reports token usage, and stops generating when the connection closes.
- A candidate that fails the bar is not forbidden.
  It runs through the extension point, outside the built-in set.

Setups this makes possible, none needing new code once the providers exist:

| Setup | Tracker | Code host | Model | Network needed |
|---|---|---|---|---|
| Demo (default) | `github` | `github` | `ollama/<tag>` | GitHub only |
| Claude | `github` | `github` | `anthropic/claude-haiku-5-5` | GitHub and Anthropic |
| Offline | `file` | `local` | `ollama/<tag>` | None once the model is pulled |
| JIRA and GitLab | `jira` | `gitlab` | either | JIRA and GitLab, and Anthropic if used |
| CI (`mock` profile) | `github` against `mock-apis` | `github` against `mock-apis` and a bare repo | `mock/fixed` | None |

#### Model configuration

A model is one string, `provider/model`, as in the author's falanx project (`FALANX_MODEL=ollama/llama3.1`).
`SFCT_MODEL_PLAN` is used by the plan call and `SFCT_MODEL_IMPLEMENT` by the harness, so the two phases can use different providers, for example a local plan and a Claude edit.
They replace `LLM_PLAN_MODEL` and `HARNESS_MODEL`.

| Provider | Key | Upstream | Notes |
|---|---|---|---|
| `ollama` | None (keyless, local) | `SFCT_OLLAMA_HOST`, default `http://ollama:11434` | The server's context length must be raised (`OLLAMA_CONTEXT_LENGTH`, see the spike) |
| `anthropic` | `ANTHROPIC_API_KEY` | The Anthropic API | How Claude Code authenticates is decision O10 |
| `mock` | None | `SFCT_MOCK_LLM_URL` | `mock` profile only |

- Keys and hosts live in the gitignored `.env`, with a committed `.env.example`.
  A model whose provider needs a key that is not set stops the stack at startup with a message that names the variable, instead of failing in the middle of a run.
- One function, `resolve_model`, parses the string into provider, bare model id, upstream URL and key variable.
  The runner and the gateway both use it, so the rule has one home.
  n8n cannot import Python, so `int-llm-plan` carries a two-line copy of the rule for `ollama/` and `mock/`.
- Before the gateway exists (slice 7), a Claude model works for `SFCT_MODEL_IMPLEMENT` only, with the key in the runner's environment and the caveat under the Haiku switch.
  The plan step stays on `ollama/` or `mock/`.
  A Claude plan arrives with the gateway, which holds the key and routes by the prefix.
- The gateway strips the prefix before it forwards, so Ollama and Anthropic only ever see their own model ids.
  Whether Claude Code accepts a `provider/model` id as its model name is a spike check (proof 10), with a fallback described there.

### State abstraction: tracker and code host ports

Decision: the seam is the n8n integration layer, with a neutral webhook contract per port operation.
Reason: the layer already exists, it already returns a neutral flat ticket (`int-jira-get-issue` turns JIRA's ADF document into `{key, summary, ...}`), and n8n is where credentials and HTTP shapes belong.
Adding Python `Protocol` classes on top would add a second seam with one implementation each.
The ports are therefore the contracts in this section, and the activities stay backend-blind.
The contract is plain HTTP, so n8n is the default host and not a requirement.
A port can be served by a small Python service instead (see the `local-backend` service below), and the worker and the `api-*` workflows reach whichever host through `SFCT_TRACKER_BASE_URL` and `SFCT_CODEHOST_BASE_URL`.

Two webhooks exist today: `int/jira-get-issue` and `int/jira-search`.
They become `tracker-get-issue` and `tracker-list-issues`, and their code moves into a per-backend folder.
`gitlab-create-mr` and `jira-comment` were planned names only: `open_mr` and `comment_ticket` are stubs that call no webhook.
The two JIRA workflows kept their code under `workflows/backends/jira/` with the neutral names until slice 11, which replaced them with the `jira-tracker` service.
Slice 4 builds all eight operations for the GitHub backend.
Six of them (`tracker-comment`, `tracker-set-status`, and all four `codehost-*`) have no earlier workflow at all.

#### Neutral shapes

```
TicketStatus = ready | running | needs-input | in-review | done | failed     // null when the tracker holds none

Ticket {
  id,                 // opaque string used in every later call: "12" (GitHub), "HOOK-102" (JIRA), a todo item id
  key,                // display string: "#12", "HOOK-102"
  title, body,        // body is markdown
  url,                // human link to the item in its tracker, or null
  status: TicketStatus | null,
  labels: [string],
  acceptance_criteria: [string],
  type?, priority?, project?,   // optional. The UI hides what is absent.
  read_only?                    // true when the agent never writes to this tracker (JIRA)
  start_refusal?                // why no run may start from this ticket (GitHub: its author is not the owner, a member or a collaborator)
}
TicketSummary = Ticket without body and acceptance_criteria

Mr {
  id, url, branch, base, title,   // url is null for a local code host MR
  state: open | merged | closed,
  head_sha,
  ci?: passing | failing | pending   // absent when the code host reports none
}
```

- `id` matches `[A-Za-z0-9._-]{1,64}`.
  The workflow id is `run-<ticket_id>-<8 hex>`, and the branch is `agent/<ticket_id>-<8 hex>`.
- `status` is the neutral vocabulary of the PoC.
  A backend maps it to its own mechanism: a label on GitHub, a workflow transition on JIRA, a field on the item in a local file.
- A tracker may be read-only (`read_only: true` on its tickets).
  It answers `tracker-comment` and `tracker-set-status` with HTTP 200 and `{read_only: true, applied: false, message}`, which is a defined answer and not a failure: the activity does not retry it, and the workflow records the write as skipped.
  A skipped write is a row in `skipped` on the run, the Comment step is `skipped`, and the run page and the Tracker and MR strip show read-only instead of in sync.
  A run on a read-only tracker still completes, and the merge request link reaches people through the code host and the run page.
- `acceptance_criteria` is a list so the plan prompt and the UI do not parse markdown.
  A backend extracts it from the body, or returns an empty list.
- `Mr.ci` is shown in the strip when present.
  The `watch_ci` step reads it before the MR gate (see Agent process), and a code host that reports none skips the watch.
  GitLab returns it in the MR response (`head_pipeline.status`), and GitHub leaves it absent until a change adds a check-runs call.

#### Port operations

All are `POST <base>/<name>` with `X-Integration-Key`, where `<base>` is `SFCT_TRACKER_BASE_URL` for the tracker operations and `SFCT_CODEHOST_BASE_URL` for the code host operations.
Both default to n8n's `/webhook/int` (`{SFCT_N8N_BASE_URL}/webhook/int` from the worker, `http://localhost:5678/webhook/int` from inside n8n).

| Port | Operation (webhook) | Input | Output |
|---|---|---|---|
| Tracker | `tracker-get-issue` | `{ticket_id}` | `Ticket` |
| Tracker | `tracker-list-issues` | `{status?: TicketStatus, limit?}` (default `ready`, limit 50) | `[TicketSummary]` |
| Tracker | `tracker-comment` | `{ticket_id, body, marker?}` | `{comment_id}`. With a `marker`, an existing comment carrying it is updated instead of duplicated. |
| Tracker | `tracker-set-status` | `{ticket_id, status}` | `{status}`. Converges: repeated calls leave the same state. |
| Code host | `codehost-get-digest` | `{hint_paths?: [string]}` | `{default_branch, files: [path], readme, snippets: [{path, text}]}` (capped, for the plan prompt) |
| Code host | `codehost-open-mr` | `{ticket_id, branch, base?, title, body}` | `Mr`. Idempotent per branch: finds the open MR for the branch, else creates it. |
| Code host | `codehost-get-mr` | `{mr_id}` | `Mr` |
| Code host | `codehost-comment-mr` | `{mr_id, body, marker?}` | `{comment_id}` |

Branch creation and commit are not port operations.
The agent edits a real checkout, so the runner clones, branches, commits and pushes with plain git, and git over HTTPS is the same on GitHub, GitLab and a local bare repo.
The port covers what is provider specific: finding or creating the MR, comments, and reading state.
What the runner needs per backend is configuration (`SFCT_GIT_CLONE_URL`, `SFCT_GIT_USERNAME`, `SFCT_GIT_TOKEN`), not a webhook.
A commit through the provider API would only be needed if a future host could not accept a push.

#### Backend selection

- Workflows live in `workflows/backends/<backend>/int-*.json`.
  The workflow names and webhook paths are the neutral ones (`int-tracker-get-issue`, path `int/tracker-get-issue`), identical in every backend.
- `SFCT_TRACKER_BACKEND` (`github`, `jira` or `file`) and `SFCT_CODEHOST_BACKEND` (`github`, `gitlab` or `local`), both defaulting to `github`, are read by `./scripts/deploy-workflows.sh`, which deploys that backend's files.
  The deploy script upserts by name, so a swap replaces the workflow bodies.
  It also deletes any `int-*` workflow that is not part of the selected set, so an operation the new backend lacks cannot stay live under a neutral path from the old one.
- `file` and `local` are served by the `local-backend` service, not by n8n, so the deploy script deploys no workflows for that port, and `stack.sh` points `SFCT_TRACKER_BASE_URL` (or `SFCT_CODEHOST_BASE_URL`) at the service.
  For the n8n-hosted backends both stay at the n8n default.
- A `*_BACKEND` value with no `workflows/backends/<value>/` folder (for example `custom`) deploys no workflows for that port, like `file` and `local`, and the port is reached at `*_BASE_URL`, which is then required.
  That is the extension point for a service that is not built in.
- The deploy script reads the two settings to choose files, and n8n also receives them (with `PROFILE`) as env so `api-profile` can report them to the pill in the UI.
  The worker, wrapper, web app and the other `api-*` workflows behave the same under every value, so they cannot drift.
- The two ports are independent, so a mixed setup (JIRA tracker with a GitLab code host, or a file tracker with a GitHub code host) works with no extra code.
- `api-tickets` and `api-run-sync` call the port operations at `SFCT_TRACKER_BASE_URL` and `SFCT_CODEHOST_BASE_URL`, so they behave the same whichever host serves a port.
  `api-tickets` calls `tracker-list-issues` instead of `jira-search`.
- Reason for deploy-time selection over a runtime switch: no dispatcher hop, no second workflow per operation, and nothing to keep in sync.
  The cost is a redeploy to swap, which is acceptable for a change that happens once per environment.
- A shared contract check, `scripts/check-ports.sh`, runs the same assertions against whichever backend is deployed (see Validation).

#### What each backend needs

| Backend | Tracker | Code host | Notes |
|---|---|---|---|
| GitHub (first) | Issues API. Status is a single `agent:*` label. | Pulls API for the MR. Git over HTTPS for branch and commit. | Details in the GitHub backend section. |
| Mock GitHub | Same workflows, base URL changed to `mock-apis` | Same, with a local bare repo as the git remote | Identical workflow JSON. Only env differs. |
| JIRA (slice 11) | Read-only, through `acli`, which the owner has logged in, so no token is configured. Opt-in by a label (`aiatm-sandbox`): only tickets that carry it are listed or readable. The agent never writes: `tracker-comment` and `tracker-set-status` answer the read-only result, and a person moves the ticket. | None. Pair it with any code host. | JIRA ids are keys (`HOOK-102`), which the neutral `id` already allows. Reads are scoped by a configured base JQL, always combined with the label filter, and ticket status is `null` unless a scope file maps JIRA statuses (`status_map`), so every labelled ticket is listed as ready. The scope file also names team groups, sprints, several opt-in labels and a read-through cache, and a skipped status write names the JIRA status a person should move the ticket to (see `docs/guides/dev-env-setup.md#the-jira-tracker-acli`). `acli` runs in the `jira-tracker` service, with the owner's `~/.config/acli` mounted read-only, and an allowlist of the two read commands is the one place that enforces read-only. |
| Local file (`file`, slice 9) | A json or yaml file named by `SFCT_TRACKER_FILE`, served by `local-backend`. Status is a field on the item. | None. Pair it with any code host. | No account needed. See the service below. |
| GitLab (slice 10) | None | `POST /projects/:id/merge_requests` (`source_branch`, `target_branch`, `title`, `description`). An open MR is found with `GET /projects/:id/merge_requests?source_branch=&state=opened`. Comments are notes (`POST .../merge_requests/:iid/notes`) with the marker in the body. `opened` maps to `Mr.state` `open`, `head_sha` is `sha`, and `ci` is `head_pipeline.status`. The digest uses the repository tree and raw file endpoints. | Config: `GITLAB_URL` (default `https://gitlab.com`), `GITLAB_PROJECT` (the `group/name` path, URL-encoded by the workflows), `SFCT_GIT_TOKEN` (the deploy script fills `GITLAB_TOKEN` from it when the GitLab backend is selected), a project access token with `api` and `write_repository`. `stack.sh` builds `SFCT_GIT_CLONE_URL` as `${GITLAB_URL}/${GITLAB_PROJECT}.git`, and the runner pushes over HTTPS with `SFCT_GIT_USERNAME=oauth2`. `Mr.id` is the MR `iid`. A 429 carries `Retry-After` and maps like GitHub's. Same idempotency pattern as GitHub. |
| Local (`local`, slice 9) | None. Pair it with any tracker. | A bare repo and one JSON record per MR on a volume, served by `local-backend`. | No account and no web page. A person reviews with `git diff`. See the service below. |

A new backend passes when `scripts/check-ports.sh` passes against it.

#### The `local-backend` service (file tracker and local code host)

`python/local_backend/` is one small FastAPI service that answers the same operations as the n8n workflows, so to the worker and the `api-*` workflows it is another base URL.
It serves the tracker routes when `SFCT_TRACKER_BACKEND=file` and the code host routes when `SFCT_CODEHOST_BACKEND=local`, and each group is absent when its backend is not selected (compose profiles `file-tracker` and `local-git`).
It requires `X-Integration-Key` like every port.

The file tracker reads `SFCT_TRACKER_FILE`, and the extension (`.json`, `.yaml` or `.yml`) picks the format.
YAML goes through `ruamel.yaml`, so a hand-edited file keeps its comments when the service rewrites it.

```yaml
tickets:
  - id: fix-greeting          # required, [A-Za-z0-9._-]{1,64}
    key: T-1                  # display string, defaults to id
    title: Greeting is missing a comma
    body: |
      Markdown body.
    status: ready             # a TicketStatus, absent means null
    labels: [area:docs]
    acceptance_criteria:
      - Output reads "Hello, world"
    comments: []              # written by tracker-comment: {id, body, marker?, at}
```

- The file is read on every request, so a person can add or edit tickets in an editor while the stack runs.
- `tracker-set-status` and `tracker-comment` read, change and rewrite the whole file through a temporary file and an atomic rename, under a lock in the service.
  A person saving the file in the same instant can lose one of the two edits (last writer wins), which is acceptable for a single-user PoC.
  Run one instance only.
- A comment with a `marker` replaces the earlier comment that carries it, so a retry never duplicates.
- An item with a missing or duplicate `id`, or an unknown `status`, makes the operation fail with a non-retryable error that names the item, so a typo is visible.
- `Ticket.url` is null, and an item with no `status` is not listed as `ready`.
- The file lives in a bind-mounted directory, so a person edits it on the host.

The local code host keeps `SFCT_LOCAL_GIT_DIR` with `repo.git` (the bare repo that the runner clones and pushes to, so `SFCT_GIT_CLONE_URL` is its path on the shared volume) and `mrs/` (one JSON file per MR).

- `codehost-open-mr` returns the MR file for the branch if one exists, else writes it (`id` is the branch with `/` replaced by `-`, state `open`).
- `codehost-get-mr` reports `merged` when the branch tip is an ancestor of the base (`git merge-base --is-ancestor`), otherwise the stored state, and takes `head_sha` from the branch ref.
  `url` is null.
- `codehost-comment-mr` appends to the MR file, and a `marker` updates in place.
- `codehost-get-digest` reads the base branch with `git ls-tree` and `git show`, capped like the others.
- The MR gate in the UI still shows the summary and the changed files from the job result.
  The `mock` profile's bare remote has the same layout, so the two share code.
- A path remote has no token and no branch protection, so the volume carries both.
  The runner container mounts only `repo.git`, owned by the runner's user and not writable by the harness's user, and does not mount `mrs/`.
  A `pre-receive` hook in `repo.git` rejects pushes to the base branch, which is the local form of branch protection.
  It does not stop a person working in the bare repo's directory directly, which is how a person merges.

### Compose profiles

Two profiles run the same system.
`live` talks to real GitHub and a real Ollama.
`mock` replaces every outer system with a local fake, so tests and failure injection need no network and no GPU.

| Service | Stack | `live` | `mock` | Differs by |
|---|---|---|---|---|
| n8n, Postgres, Traefik | `stacks/n8n` | yes | yes | Env only (`GITHUB_API_URL`, `PROFILE`, `SFCT_TRACKER_BACKEND`, `SFCT_CODEHOST_BACKEND`, `SFCT_TRACKER_BASE_URL`, `SFCT_CODEHOST_BASE_URL`, `SFCT_LLM_URL`, `SFCT_MODEL_PLAN`) and the backend's credential value (`GitHub Token`, and from slice 10 `GitLab Token`). |
| Temporal | `stacks/temporal` | yes | yes | Nothing |
| wrapper, worker | `stacks/ticket-agent` | yes | yes | Env only |
| agent-runner | `stacks/ticket-agent` | yes | yes | `SFCT_HARNESS` and the git remote |
| inference-gateway | `stacks/ticket-agent` | yes | yes | `MODEL_*` and the upstream settings (`SFCT_OLLAMA_HOST`, `SFCT_MOCK_LLM_URL`) |
| ollama | `stacks/ticket-agent`, profile `live` | yes | no | Optional GPU reservation. A one-shot job pulls the tags named in `MODEL_*`, and the service sets the server's default context length (`OLLAMA_CONTEXT_LENGTH`, value from the spike), because Ollama's default is 4096. On `ai-atm` and `agent-net` until the gateway exists, then on `ai-atm` only. |
| ollama-relay | profile `host-ollama` | opt-in | no | Only when Ollama runs on the host (decision O2) |
| local-backend | `stacks/ticket-agent`, profiles `file-tracker` and `local-git` | opt-in | opt-in | Serves the file tracker, the local code host, or both. `stack.sh` adds the profiles when the backend values select them. |
| mock-apis | `stacks/ticket-agent`, profile `mock` | no | yes | Serves GitHub-shaped issues and PRs (GitLab and JIRA shapes from slices 10 and 11), the mock LLM, failure injection |
| git remote (bare repo on a volume) | profile `mock` | no | yes | Stands in for the GitHub or GitLab remote |

- Shared: every n8n workflow JSON including the GitHub backend, the wrapper, worker, runner and gateway code, and the web app.
- Different: base URLs, credentials, the harness adapter, the model, the Dev drawer (mock only), and how the data is seeded.
- Switch: `scripts/stack.sh <live|mock> <up|down>` sets `COMPOSE_PROFILES` and the env file for all three stacks, because n8n reads its base URLs at container creation.
  It adds `file-tracker` or `local-git` when those backends are selected.
  Secrets stay in each stack's gitignored `.env` (`SFCT_INTEGRATION_KEY`, `SFCT_GIT_TOKEN`, `ANTHROPIC_API_KEY`, `SFCT_GITHUB_REPO`).
  The non-secret per-profile settings are committed as `live.env` and `mock.env` in both `stacks/n8n/` and `stacks/ticket-agent/`, and the script passes `--env-file .env --env-file <profile>.env`, so the profile wins for every name it defines.
  `mock.env` defines a dummy for every secret name above, `stack.sh mock` unsets those names in its own shell, and it passes the resolved values to `deploy-workflows.sh`, so no real token reaches the `mock` stack or its n8n credentials.
  Providers are chosen with shell variables, which compose ranks above env files: `SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh live up`.
  The `mock` profile with `SFCT_CODEHOST_BACKEND=gitlab` (slice 10) points that backend at the mock service through `mock.env`, and with `SFCT_TRACKER_BACKEND=jira` (slice 11) the `jira-tracker` service runs a fake `acli` over the mock JIRA.
  After the stacks are up the script runs `deploy-workflows.sh`, so the workflows always match the profile.
  Switching profile, or either `*_BACKEND` value, also recreates the Temporal dev volume, so the run list never mixes histories whose ticket ids and branches belong to different systems.
  `stack.sh` remembers the last profile and backend values, and while the stack is up it refuses to recreate the volume when `GET /runs/active` is above 0, unless it is forced.
- Isolation of the agent: the runner joins a second network, `agent-net`, and not `ai-atm`.
  The worker, the wrapper and the gateway join both.
  The wrapper joins `agent-net` so it can read a job's tool-call trace and the runner's guard verdict, and it is no more reachable than the worker is: every wrapper route needs the integration key, which the runner and the harness do not have.
  n8n and Temporal are only on `ai-atm`, so a harness process cannot call the n8n webhooks (which include `run-action`) or the Temporal frontend.
  The runner still reaches the code host, because `agent-net` is an ordinary bridge with outbound access.
  Before the gateway exists it also reaches Ollama directly, so Ollama is on both networks.
  Slice 7 takes Ollama off `agent-net`, which makes the gateway the only model endpoint the harness can reach.
  The runner holds no `SFCT_INTEGRATION_KEY`.
- Host ports: every published port binds `127.0.0.1`.
  The n8n stack currently publishes port 80 on all interfaces.
  A run now pushes to a real repo and holds the GPU, so slice 4 binds it to `127.0.0.1`.
- Mock JIRA stays as code (`mock_apis/jira.py` and its tests) and is not used by either profile until `SFCT_TRACKER_BACKEND=jira`, where slice 11's fake `acli` reads it.
  The `int-jira-*` workflows moved to `workflows/backends/jira/` in slice 4, and slice 11 removed them for the `jira-tracker` service.
- The `mock` profile serves the GitHub endpoints the GitHub backend uses.
  Slice 10 adds a mock GitLab beside it (`mock_apis/gitlab.py`, GitLab-shaped merge request and notes endpoints), so CI exercises the GitLab backend with no account.
- The mock LLM keeps its `fixed` and `fail` modes.
  Its `pass` mode (forward to Ollama) goes away, because the `live` profile reaches Ollama through the gateway.

### Repo layout and runtime

- `web/` - the SPA.
- `python/ticket_agent/` - `models.py`, `workflows.py`, `activities.py`, `worker.py`, `api.py` (wrapper), `service.py`.
  The existing `python/worker.py` and `python/start_workflow.py` stay as the getting-started example.
- `python/agent_runner/` - the runner service, the workspace and git handling, and the harness adapters (`claude_code`, `tool_loop`, `fake`).
- `python/inference_gateway/` - the gateway (guardrails slice).
- `python/mock_apis/` - the mock service.
- `python/local_backend/` - the file tracker and local code host service (slice 9).
- `workflows/` - n8n workflow JSON.
  `api-*` (web-facing), `lib-*` (shared sub-workflows such as `lib-integration-response`) and `int-llm-plan` (it belongs to neither port) stay flat.
  `int-tracker-*` and `int-codehost-*` live under `workflows/backends/<backend>/` for the n8n-hosted backends (`github`, `jira`, `gitlab`).
  `int-llm-implement` was removed in slice 5, when the runner took over the implement step.
- `stacks/ticket-agent/compose.yaml` - runs wrapper, worker, runner, gateway and, by profile, Ollama and the mock apis.
- All stacks join the external Docker network `ai-atm` (`docker network create ai-atm`), so containers reach each other by service name (`n8n`, `temporal`, `wrapper`, `agent-runner`, `inference-gateway`, `mock-apis`).
  Temporal publishes only on `127.0.0.1`, which is why host addresses are not used.
- Because n8n is on two networks, the n8n service carries the label `traefik.docker.network=n8n-compose_default`.
  Without it Traefik picks the wrong network and returns 504.
- Config by env var, grouped by what it configures:
  - Core: `PROFILE`, `TEMPORAL_ADDRESS`, `SFCT_N8N_BASE_URL`, `SFCT_INTEGRATION_KEY`, `SFCT_RATE_CAP_PER_HOUR`, and in n8n `SFCT_WRAPPER_URL` and `SFCT_MOCK_ADMIN_URL` (mock only).
  - Tracker and code host: `SFCT_TRACKER_BACKEND`, `SFCT_CODEHOST_BACKEND`, `SFCT_TRACKER_BASE_URL`, `SFCT_CODEHOST_BASE_URL`.
    GitHub: `SFCT_GITHUB_REPO`, `SFCT_GIT_TOKEN`, `GITHUB_API_URL`.
    GitLab: `GITLAB_URL`, `GITLAB_PROJECT`, `SFCT_GIT_TOKEN`.
    JIRA: `SFCT_JIRA_BASE_JQL`, `SFCT_JIRA_SANDBOX_LABEL`, `SFCT_JIRA_SITE_URL`, `SFCT_JIRA_ACCEPTANCE_FIELD`, `SFCT_ACLI_CONFIG_DIR` (the owner's `acli` login, mounted read-only), and no token, because `acli` holds the login.
    Local: `SFCT_TRACKER_FILE`, `SFCT_LOCAL_GIT_DIR`.
  - Runner git: `SFCT_GIT_CLONE_URL`, `SFCT_GIT_USERNAME` (default `x-access-token`), `SFCT_GIT_TOKEN`.
    `stack.sh` fills them from the selected code host's settings, and for `local` the clone URL is a path and there is no token.
  - Model and harness: `SFCT_MODEL_PLAN`, `SFCT_MODEL_IMPLEMENT`, `SFCT_HARNESS`, `SFCT_HARNESS_TIMEOUT_S`, `SFCT_LLM_URL`, `SFCT_LLM_PLAN_TIMEOUT_S`, `SFCT_MIN_LLM_TOKENS`, `SFCT_OLLAMA_HOST`, `OLLAMA_CONTEXT_LENGTH` (the `ollama` service), `SFCT_MOCK_LLM_URL`, `ANTHROPIC_API_KEY` (only for `anthropic/` models), and `CLAUDE_CODE_OAUTH_TOKEN` if O10(b) is chosen.
  - Gateway: `SFCT_INFERENCE_TPM_LIMIT`, `SFCT_INFERENCE_MAX_CONCURRENT`, `SFCT_INFERENCE_QUEUE_WAIT_S`, `SFCT_INFERENCE_UPSTREAM_TIMEOUT_S`.
  The worker reads the activity settings and the `*_BASE_URL` ones, the runner the harness and git ones, the gateway the provider table and limits, and n8n the backend specific, `SFCT_LLM_URL` and `SFCT_MODEL_PLAN` ones.
  `stack.sh` passes the same `SFCT_MODEL_PLAN` and `SFCT_MODEL_IMPLEMENT` to both stacks, so n8n, the wrapper and the runner agree.
- `SFCT_INTEGRATION_KEY` is one shared secret that must match in `stacks/n8n/.env` and `stacks/ticket-agent/.env` (both gitignored, template in `.env.example`).
  Both compose files use `${SFCT_INTEGRATION_KEY:?}`, so a stack refuses to start without it, and every key check rejects an empty header.
- Tokens and keys (`SFCT_GIT_TOKEN`, `ANTHROPIC_API_KEY`) live only in the gitignored env files.
  The runner receives the token for git, and the agent process never does (see The implement step).
- n8n sets `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` so integration workflows can read base URLs from `$env`.

### Versions and build tooling

- Versions in use: n8n 2.4.4, Temporal dev server 1.32.0 (image `temporalio/temporal:1.9.1`, where 1.9.1 is the CLI version), `temporalio` 1.34.0 for Python 3.12, FastAPI, httpx, Pydantic 2, pytest with pytest-asyncio.
  The host Ollama is 0.20.5.
- Workflow updates work on both the live dev server and the time-skipping test environment.
  This was verified with a probe workflow.
- n8n tooling in a Claude session:
  - The `n8n-community` MCP server (`npx -y n8n-mcp`, needs `N8N_API_URL` and `N8N_API_KEY`) is the known workflow builder: create, partial update, validate and autofix.
  - The instance MCP server `n8n-mcp` was found to expose only `search_workflows`, `get_workflow_details` and `execute_workflow`, while `AGENTS.md` and `docs/guides/dev-env-setup.md` say it can build workflows.
    The two disagree and neither was re-checked for this revision.
    Confirm which is true before the first slice that edits workflows.
  - If neither can build, the fallback is the n8n REST API (`/api/v1/workflows`) with the API key.
  - A failure to start `n8n-community` with `ENOTEMPTY` is a corrupt npx cache.
    Delete the matching `~/.npm/_npx/<hash>` directory.
- Workflow files: the JSON in `workflows/` is the source of truth.
  `./scripts/deploy-workflows.sh` deactivates, updates and reactivates each one, so an active workflow is never edited in place.
  Edits made in the n8n editor must be copied back into the JSON by hand with the placeholders restored.
  Do not use `export-workflows.sh` or `import-workflows.sh` for these workflows, because export writes `<id>.json` files with resolved ids and import would load the placeholder files as broken duplicates.
- Webhook conventions: production URLs only, a Respond to Webhook node for explicit status codes, and an `X-Integration-Key` check on every `int-*` webhook and on every call from n8n to the wrapper.
  The check is one shared Header Auth credential named `Integration Key`.
- The deploy script creates a `GitHub Token` Header Auth credential from `GITHUB_TOKEN`, which the deploy script fills from `SFCT_GIT_TOKEN`, and updates its value on every run.
  Slice 10 adds `GitLab Token` (from `GITLAB_TOKEN`, filled from `SFCT_GIT_TOKEN`) the same way, created only when its backend is selected.
  The JIRA backend holds no credential, because `acli` carries its own login.
  This differs from the integration key, which is created once, because the token changes with the profile: a dummy value in `mock`, the real token in `live`.
  Updating it on every run means a profile switch cannot leave a stale credential behind.

## Contracts

These are the single source of truth.
Every component implements against this section.

### 1. Web to n8n (`/webhook/...`, JSON)

| Method and path | Request | Response |
|---|---|---|
| `GET /webhook/profile` | - | `200 {profile: "live"\|"mock", tracker, codehost, harness, model_plan, model_implement}`. `tracker` and `codehost` come from n8n env, and the rest from the wrapper's `GET /config`. |
| `GET /webhook/tickets` | `?status=` (default `ready`) | `200 [TicketSummary]` |
| `GET /webhook/rate` | - | `200 {used, cap, window_s: 3600, resets_in_s, llm_blocked_until, window_tokens, tpm_limit, degraded?}` |
| `POST /webhook/runs` | `{ticket_id, budget_preset: "100k"\|"200k"\|"400k"}` | `202 {run_id}` or `429 {error: "rate_cap"\|"llm_limit", used, cap, retry_after_s}` or `409 {error: "ticket_busy", run_id}` or `409 {error: "harness_refused", message}` (the runner's subscription guard, see "Subscription guard") or `403 {error: "ticket_refused", message}` (the tracker's `start_refusal`) or `400 {error}` or `503 {error: "worker_unavailable"}` |
| `GET /webhook/runs` | - | `200 [RunSummary]` (a row has `state: UNKNOWN` and null spend when the worker is offline) |
| `GET /webhook/run?id=<run_id>` | - | `200 RunView` (with `degraded: true` when the worker is offline) or `404` |
| `GET /webhook/run-trace?id=<run_id>&step=implement&iteration=1` | - | `200 {entries: [TraceEntry]}` (empty for a step with no agent job), or `404 {error: "not_found"}`, or `503 {error: "runner_unavailable"}`. The wrapper finds the step's `detail.job_id` and reads the runner's trace for it. The run page fetches it when the tool-call list is opened and follows it while the step runs. |
| `GET /webhook/run-sync?id=<run_id>` | - | `200 {in_sync, reason?, tracker: {status, expected, in_sync, url}, mr: null \| {state, expected, in_sync, url, head_sha, ci?}, checked_at}` or `404`. n8n computes `expected`, `in_sync` and the plain-language `reason` from the table in Contract 3, so the web app owns no run logic. |
| `POST /webhook/run-sync` | `{run_id}` | `200` as above, after setting the expected status with `tracker-set-status`. This is the Reapply status button. |
| `POST /webhook/run-action` | `{run_id, action, payload?}` | `202 {state}` or `400 {error: "unknown_action"\|"invalid_payload"}` or `404 {error: "not_found"}` or `409 {error: "invalid_state"\|"rate_limited", state, resume_after?}` or `503 {error: "worker_unavailable"}` |
| `GET /webhook/dev/config` | - | `200 {failures: [Rule], latency_ms: {llm, tracker, codehost}, tpm_limit, links}` in `mock`. In `live` it returns `{tpm_limit, links}` only. |
| `POST /webhook/dev/failures` | `Rule` or `{clear: true}` | `200`. Mock profile only. |
| `POST /webhook/dev/latency` | `{target, ms}` or `{reset: true}` | `200`. Mock profile only. |
| `POST /webhook/dev/llm-limit` | `{tokens_per_minute}` | `200`. Sets the gateway limit, in both profiles. |
| `POST /webhook/dev/reset` | `{force?: true}` | `200` (resets mock data, not Temporal history) or `409 {error: "runs_active", active}` when runs are active and `force` is not set. Mock profile only. |

`action` is one of `approve_plan`, `reject_plan` (`payload.feedback`), `approve_mr`, `request_changes` (`payload.feedback`), `answer` (`payload.answers`), `extend_budget` (`payload.tokens`, defaulting to the preset allowance of the exhausted phase, which is the `default_extend_tokens` the gate carries), `pause`, `resume`, `restart` (valid only in `FAILED`), `cancel`.
A `resume` after a rate-limit pause is rejected with `409 rate_limited` until `resume_after`.
Route parameters are avoided in favour of query and body to keep the n8n webhook setup trivial.
`run-sync` is separate from `run` on purpose.
`run` reads only Temporal and is polled every 2 seconds.
`run-sync` calls the tracker and the code host, so the UI polls it every 20 seconds, after each state change, and on a Check now button.
That keeps GitHub traffic near 6 calls per minute per open run page, far inside the 5,000 requests per hour that GitHub documents for a user token.
`api-run-sync` fetches the run from the wrapper, then calls `tracker-get-issue` and `codehost-get-mr` over HTTP (same pattern `api-tickets` uses), and joins them with the expected status table below.
The `api-dev-*` workflows call the mock `/_admin/*` endpoints and the gateway admin endpoints directly.
`api-dev-reset` first asks the wrapper `GET /runs/active` for the number of open runs (every run that has not ended, which includes a `FAILED` one waiting for a restart), and answers `409 runs_active` unless `force` is set.

### 2. n8n to wrapper (HTTP, header `X-Integration-Key`)

- `POST /runs`, `GET /runs`, `GET /runs/{id}`, `GET /runs/{id}/trace?step=&iteration=`, `POST /runs/{id}/actions/{action}`, `GET /rate`, and `GET /runs/active` (the count of open runs, a `FAILED` run included), with the same bodies and status codes as above.
- `GET /config` returns `{harness, model_plan, model_implement}` from the wrapper's env (`SFCT_HARNESS`, `SFCT_MODEL_PLAN`, `SFCT_MODEL_IMPLEMENT`).
- A missing or wrong `X-Integration-Key` is `403`, with FastAPI's default `{detail}` body today.
  Slice 7 reshapes it to the `{error}` form used everywhere else.
- The wrapper maps `run_id` to the Temporal workflow id one to one.

### 3. Shapes

```
RunState = RUNNING | AWAITING_ANSWER | AWAITING_PLAN_APPROVAL | AWAITING_MR_REVIEW | PAUSED
         | BUDGET_EXCEEDED | FAILED | CANCELLED | COMPLETED   // FAILED waits for restart or cancel
         | UNKNOWN            // set by the wrapper only, when the worker is offline and the state cannot be read
Step     = fetch_ticket | plan | answer | approve_plan | implement | open_mr | watch_ci | review_mr | comment
StepStatus = pending | running | retrying | waiting | done | failed

RunSummary { run_id, ticket_id, ticket_key,   // ticket_key is Ticket.key, the display string
             title, state, current_step, spent_tokens,
             total_tokens, cost_usd, started_at, updated_at }

RunView {
  run_id, ticket: TicketSummary,
  state, current_step,
  pause_requested, pause: null | {reason: "user"|"rate_limit", resume_after?},
  steps: [{step, iteration, status, attempts, started_at, duration_ms, tokens, cost_usd, last_error, feedback, answers}],
  budget: {preset, total_tokens, spent_tokens, cost_usd,
           phases: {plan: {allowance, spent}, implement: {allowance, spent}}},
  gate: null
      | {kind: "plan", plan_md, confidence}
      | {kind: "questions", asked_by: "plan"|"implement", round, questions: [{id, text}]}
      | {kind: "mr", mr_url, summary, files_changed, commits}
      | {kind: "budget", phase, default_extend_tokens},
  retry: null | {step, attempt, max_attempts, last_error, next_retry_at},
  mr: null | {id, url, branch, commits},   // commits is JobResult.commit_count
  result: null | {mr_url, comment_id},
  error: null | {step, message},
  warnings: [{kind: "tracker_sync", message}],
  rate: {used, cap, llm_blocked_until},
  degraded            // true when the worker is offline and only describe() data is available; rate is then null
}

Rule { target: "llm"|"tracker"|"codehost", mode: "429"|"403_rate_limit"|"500"|"503"|"timeout",
       count?: int, until_cleared?: true }
```

- The UI badge set stays at nine entries: running, waiting for you (all three awaiting states), paused, retrying, budget exceeded, failed, cancelled, completed, and offline (for `UNKNOWN`).
- `feedback` on a step row is the reviewer text that caused that iteration.
  `answers` is the question and answer pairs that caused it.
  Both are null otherwise.
- "Retrying" is not a `RunState`.
  It is shown when `state = RUNNING` and `retry` is non-null.
- The retry log shows, per step, the attempt count, the last error and the next retry time.
  Temporal does not record each failed attempt in history, so a per-attempt list is not available.
- `steps` has one row per execution.
  A re-plan, a question round, a re-implement after rework, an Extend or Resume that starts a job again, and a repeated `open_mr` each append a new row with the next `iteration` number (starting at 1).
  A retried activity attempt does not append a row, so it keeps its `job_id`.
- `pause_requested` is true between a user `pause` and the step boundary where the state becomes `PAUSED`.
- `warnings` holds non-fatal problems.
  A failed tracker label update is a warning and never fails the run.

Expected tracker status per run state, used by `run-sync` to compute `in_sync`:

| Run state | Expected `TicketStatus` | MR |
|---|---|---|
| `RUNNING` (before `open_mr`) | `running` | none |
| `RUNNING` (rework after review, or watching CI) | `running` | open |
| `AWAITING_ANSWER`, `AWAITING_PLAN_APPROVAL` | `needs-input` | none, or open if raised during rework |
| `AWAITING_MR_REVIEW` | `in-review` | open |
| `PAUSED`, `BUDGET_EXCEEDED` | unchanged from the interrupted state | unchanged |
| `FAILED` | `failed`, and `running` again after a restart | open if one existed |
| `CANCELLED` | `ready` (pickable again) | left open for a human to close |
| `COMPLETED` | `done` | open |

The tracker is a projection of the run, and Temporal is the source of truth.
A mismatch (for example a person relabels the issue by hand, or the PR was closed) is shown and never auto-corrected.

### 4. Wrapper to Temporal

- Task queue `ticket-to-mr`.
- `TicketToMrWorkflow.run(RunInput{ticket_id, preset})`, workflow id `run-<ticket_id>-<8 hex>`.
- Query `get_view` returns `RunView` without `rate`, without `degraded`, and without live retry info.
- The wrapper overlays live retry info from `describe().pending_activities` (`attempt`, `last_failure`, next scheduled time): the top-level `retry` block, and `status = retrying` plus `attempts` on the matching step row.
  It also adds the `rate` block.
- One update, `act(action, payload) -> {state}`, handles all ten actions.
  Its validator rejects an action that does not apply to the current state with `ApplicationError(type="invalid_state")`, and a `resume` before `resume_after` with `ApplicationError(type="rate_limited")`.
  The wrapper maps these to `409`.
  There is no separate pre-check and no race.
- `restart` is valid only in `FAILED` and takes no payload.
  Any other state answers `invalid_state`, and so does a run that ended before restart existed.
- `answer` is valid only in `AWAITING_ANSWER`.
  Its validator requires every question id answered once, each answer 1 to 2000 characters, and no unknown ids, else `ApplicationError(type="invalid_payload")`.
- Queries and updates need a running worker.
  The wrapper gives every call that needs one a 3s timeout, and decides the worker is offline when a call times out or the task queue has no recent poller.
  When it is offline:
  - `GET /runs/{id}` returns a degraded `RunView` built from `describe()`: `degraded: true`, `state: UNKNOWN`, no gate, no `rate`.
  - `GET /runs` returns, for each run whose query timed out, a row with `state: UNKNOWN` and null spend.
  - `GET /rate` still returns the run count, which comes from Temporal visibility and needs no worker, with `degraded: true`.
  - `POST /runs` and `POST /runs/{id}/actions/{action}` return `503 {error: "worker_unavailable"}`, and no run is started.
    `start_workflow` succeeds with no worker running, so the wrapper first checks that the task queue has a recent poller (`DescribeTaskQueue`) and refuses the start when it has none.
  - The UI shows a "worker offline, runs are safe" banner, the `offline` badge for `UNKNOWN`, and no actions.
- Run list: list workflows of type `TicketToMrWorkflow`, newest first, capped at the 50 most recent, and add every still-running one older than that (also capped at 50), so a run waiting at a gate cannot fall off the list.
  Then query each in parallel with the same 3s timeout.
- Run-start cap: the wrapper counts workflows of that type started in the last hour from Temporal visibility and refuses a start at `SFCT_RATE_CAP_PER_HOUR` (default 5).
  It also refuses a start for a ticket that already has an open run (`409 ticket_busy`), and a `FAILED` run is open until it is restarted or cancelled.
  Both checks are best effort: visibility lags and the workflow id is random, so a double submit can start two runs.
  The UI disables Start after the first click.
  The upgrade is a deterministic per-ticket lock id with the conflict policy set to fail.
  - Simplification of the original design: there is no `RateLimiterWorkflow`.
    The count-then-start sequence is not atomic, so two simultaneous starts can both pass.
    That is acceptable for one local user.
    The upgrade is the original limiter workflow with a `try_acquire` update.
- The inference limit does not live in Temporal.
  The gateway owns it (see Guardrails on local inference), and the wrapper and activities read its `GET /status`.

### 5. Activities to integrations

| Activity | Default target | Input | Output |
|---|---|---|---|
| `fetch_ticket` | n8n `tracker-get-issue` | `{ticket_id}` | `Ticket` |
| `sync_tracker_status` | n8n `tracker-set-status` | `{ticket_id, status}` | `{status}` |
| `llm_plan` | n8n `llm-plan` (n8n calls the gateway, or the upstream before the guardrails slice) | `{run_id, ticket, digest, feedback?, answers?, allow_questions, max_tokens}` | `{outcome: "plan"\|"questions"\|"budget", plan_md?, confidence?, questions?, usage}` |
| `implement` | agent-runner `POST /jobs`, then poll | See The implement step | `JobResult` (every outcome is a result) |
| `open_mr` | n8n `codehost-open-mr` | `{ticket_id, branch, title, body}` | `Mr` |
| `comment_mr` | n8n `codehost-comment-mr` | `{mr_id, body, marker}` | `{comment_id}` |
| `comment_ticket` | n8n `tracker-comment` | `{ticket_id, body, marker}` | `{comment_id}` |
| `get_digest` | n8n `codehost-get-digest` | `{hint_paths?}` | digest |

- `llm_plan` runs `get_digest` first and passes the digest on, so a plan has repo context.
- Every activity except `implement` and `llm_plan` calls a port operation at `SFCT_TRACKER_BASE_URL` or `SFCT_CODEHOST_BASE_URL`.
  They default to n8n's webhooks and point at `local-backend` for `file` and `local`, so the "n8n" in the table is the default host.
- `implement` goes to the runner, an internal service like the wrapper, because a multi-minute job does not suit a webhook.
  The port hosts are the only place that knows a tracker or a code host, and the runner only speaks git.
- `api-tickets` and `api-run-sync` call the ports over HTTP at `SFCT_TRACKER_BASE_URL` and `SFCT_CODEHOST_BASE_URL`, which default to `http://localhost:5678/webhook/int` from inside n8n (same `Integration Key` credential), because a webhook workflow cannot be run by an Execute Workflow node.
- The MR title is `<ticket key>: <ticket title>`.
  The body holds the approved plan, the harness summary, the model, the token usage, and a markdown link to the ticket built from `Ticket.url`, so it works for any tracker.
  The activity does not write a provider's auto-close keyword, so merging the PR does not close the issue.
  The `open_mr` call is idempotent per branch.
  A second call after Request changes returns the same MR, and the new commit is already on the branch, so `comment_mr` posts what changed.
- Integration error contract: on failure the workflow responds with the upstream HTTP status and `{error: {status, retryable, retry_after_s?, message}}`.
- The activity wrapper maps 5xx and timeouts to a retryable `ApplicationError`, and a 429 to a retryable one that honours `retry_after_s` through `next_retry_delay`.
  One exception: for the model call, a 429 while the gateway's `GET /status` shows `blocked_until` in the future becomes the non-retryable `LlmRateLimited` (see Inference limit pause).
  A 429 from a full queue carries no `blocked_until`, so it stays a normal retry.
  Other 4xx are non-retryable.
  A 404 from n8n on `/webhook/int/*` whose body lacks the contract `error` object means the webhook is inactive, for example during a redeploy.
  The client treats it as a retryable 503.
  `lib-integration-response` also maps GitHub's rate-limit 403 to 429 (see GitHub backend).
- Timeout alignment: each n8n HTTP Request node in a tracker or code host workflow times out at 10s, and an operation makes at most four calls in series, so a whole operation stays under the 45s activity start-to-close.
  A single slow call returns the 504 contract response.
  A chain that is slow overall hits the activity timeout, and Temporal retries it.
  To keep a retry from racing a still-running n8n execution, a comment write creates and then lists again, and deletes any later duplicate that carries the same marker.
  The plan call is the exception: its n8n node times out at `SFCT_LLM_PLAN_TIMEOUT_S` minus 10s, so the contract response arrives before the activity gives up.
  This settles the timeout conflict recorded in #3.

### 6. n8n integration workflows to services

- Tracker and code host: the selected backend's endpoints with its base URL and credential.
  GitHub's are listed in the GitHub backend section (`GITHUB_API_URL`, the `GitHub Token` credential), and the GitLab and JIRA ones in What each backend needs.
  The `file` and `local` providers call no outside service.
- Plan LLM: `POST {SFCT_LLM_URL}/v1/messages` in the Anthropic Messages shape, with `model` set to `SFCT_MODEL_PLAN`, the header `X-Run-Id: <run_id>` and the reply's `usage.input_tokens` and `usage.output_tokens`.
  Until the gateway exists, n8n strips the provider prefix itself and supports `ollama/` and `mock/` only.
  `SFCT_LLM_URL` is the gateway.
  Before the guardrails slice it is Ollama's Anthropic-compatible endpoint (live) or the mock LLM (mock), which take the same request and ignore the header.
  The gateway reads the run from that header, or from a `/run/<run_id>` path prefix for a harness that cannot add a header (the spike checks which it can do).
- Error shapes follow the real services, for example the Anthropic `{"type":"error","error":{"type":"rate_limit_error",...}}` body with a `retry-after` header on 429.
- Admin, mock only, relative to `SFCT_MOCK_ADMIN_URL`: `POST /failures`, `POST /latency`, `POST /reset`, `GET /config`, and `POST /llm-mode`.

## Workflow design

### Happy path and gates

```
fetch_ticket -> [sync running] -> plan ----> [GATE plan] -> implement -> open_mr -> watch_ci -> [GATE mr] -> comment -> [sync done] -> COMPLETED
                                   |  ^  reject_plan(feedback)  ^           | request_changes(feedback)
                                   |  +-------------------------+           +--> back to implement
                                   +--> [GATE questions] --answer--> back to plan (or to implement, same loop)
```

- Gates wait on `act` with no timeout.
  The run stays `AWAITING_*` for as long as it takes and costs nothing while waiting.
- Reject, Request changes and answers loop back with the text appended to the next model input.
  Rework tokens count against the budget.
- `sync_tracker_status` runs at every state change in the table above, as a best-effort activity with the integration retry policy.
  If it still fails it adds a `warnings` entry and the run goes on.
- `comment` posts the MR link and a summary to the ticket, updating an existing comment that carries the run's marker.

### Clarifying questions

A plan (or an implement job) may come back with questions instead of a result.
The run waits in `AWAITING_ANSWER` and the UI shows a prompt box.

- Protocol, so any model works: the plan prompt asks for exactly one of two shapes.
  A reply whose first non-empty line is `QUESTIONS` is followed by a numbered list.
  Any other reply is a plan that ends in `Confidence: <0 to 1>`.
  `int-llm-plan` parses the reply with the same tolerant approach it uses today.
  No provider tool calling or JSON mode is required, so small local models, the mock LLM and Haiku all work the same way.
- A reply that is neither shape is a plan.
  A plan with no `Confidence:` line gets 0.5, so the gate flags it instead of trusting it.
- Limits: at most 5 questions of at most 300 characters each (extra questions are dropped and long ones truncated), and at most 2 rounds per phase.
  After the second round the prompt carries `allow_questions: false` and tells the model to state its assumptions in the plan.
  This stops a model that asks forever.
- Workflow: a questions result puts the run in `AWAITING_ANSWER` with `gate: {kind: "questions", ...}`.
  The `answer` action carries `{answers: [{id, text}]}`.
  The workflow then calls the model again with the question and answer pairs appended, as a new `plan` row whose `answers` field is set.
- Implement: the harness job result may carry `outcome: needs_input` and `questions`.
  It uses the same state and the same `answer` action, and the answers go into the next job as `answers`.
  The loop code is shared with the plan phase.
- UI: one text area per question, a chip "Use your best judgement" that fills the answer, and one Submit.
  Approve-style defaults apply: the chip makes it a one-click answer.
- Native ask-user tools (such as the `AskUserQuestion` tool in interactive Claude Code) are not used.
  They are not available in headless mode and not portable across models.
  An adapter for a harness that has its own question mechanism maps it onto `needs_input`.
- Token spend for a question round counts against the phase allowance like any other call.

### Budget

- Presets with a fixed phase split baked in, sized from the spike and the first live runs (decision O5, "Observed results (slice 5)"), then from a Claude Code plan session:

| Preset | Plan allowance | Implement allowance |
|---|---|---|
| 100k | 30k | 70k |
| 200k | 60k | 140k |
| 400k | 120k | 280k |

- The first split gave the plan 10 percent, which held a one-call plan of about 3k tokens.
  A plan with a run token is a Claude Code session, and one Haiku plan session on a small ticket counted 8.4k under the counting rule below, so the plan gets 30 percent and two plans fit in the smallest preset.
  A run started before the change keeps the 10 percent split, through `workflow.patched("plan-session-budget")`.
- Plan covers `plan`, question rounds and re-plans.
  Implement covers `implement` and rework.
  The total is the sum, tracked alongside the phases.
- A step counts its input, output and cache write tokens in full, and one token for every 10 cache read tokens, rounded up.
  A cache read costs about a tenth of an input token, and a Claude Code session rereads its own context on every turn, so counted in full the reads made up most of a session's count.
  A run started before the change counts cache reads in full.
  The step row keeps the raw counts, and cost uses all four at their own rates.
- Counts come from real usage: Ollama reports `prompt_eval_count` and `eval_count` natively, and on its Anthropic-compatible endpoint as `usage.input_tokens` and `usage.output_tokens`, which its docs call approximations from the model tokenizer.
  The gateway records them per call (guardrails slice).
  Before then the activity result `usage` is the count.
- Before each model call or harness job the workflow computes `remaining = allowance - spent`.
  If `remaining` is below `SFCT_MIN_LLM_TOKENS` (default 500) it does not call and the state becomes `BUDGET_EXCEEDED` for that phase.
  Otherwise the activity receives `max_tokens = remaining`.
- A harness job makes many model calls.
  Once the gateway has counted the job's allowance it refuses further calls for that run, the harness stops, and the job ends with `outcome: interrupted`, `reason: budget`, with its partial edits pushed as work in progress.
  The job returns as a result with its `usage`, the workflow charges it, and the state becomes `BUDGET_EXCEEDED`.
  `usage` is the gateway ledger total for the job once the gateway is in the path.
  It is the harness report when the ledger holds no rows for the job, which is the case before the gateway exists and for the `fake` harness.
  A harness killed before it reports leaves its tokens uncounted until the gateway exists, which is why budgets are enforced from slice 7.
  Charging before acting keeps Extend from being a free reset: the next job's allowance is computed from the corrected `spent`.
- `extend_budget` adds tokens to that phase and the total, then the run continues from where it stopped.
  For the implement phase it starts a new job on the same branch with the instruction to continue from the existing commits.
  If the extension still leaves `remaining` below `SFCT_MIN_LLM_TOKENS`, the state becomes `BUDGET_EXCEEDED` again.
  `cancel` ends it.
- A call that finishes over the allowance keeps its result and is not redone.
  The check is made before each call or job, so a plan call that overshoots still reaches the plan gate, and the stop comes before the next call in that phase.
  A harness job is stopped from inside by the gateway, and reaches `BUDGET_EXCEEDED` through its `interrupted` result.
- Before its first model call the activity sets the gateway allowance for the job: `PUT /runs/<run_id>/allowance {job_id, tokens}` with `remaining`.
  The `job_id` is `<run_id>-plan-<iteration>` for a plan call and the runner's job id for a job.
  A PUT for a `job_id` that already has an allowance changes nothing, so a retried attempt sees what the earlier attempts used and cannot reset its allowance.
  Ledger rows carry the `job_id`.
  A plan retry that arrives after the allowance is spent is refused by the gateway, and `llm_plan` returns `{outcome: "budget", usage}`, which the workflow turns into `BUDGET_EXCEEDED`.
- Cost is `usage` times per-model rates held in worker config, and is display only.
  Local models are 0.
  When a harness reports its own cost (Claude Code reports `total_cost_usd`), that value is used.

### Pause and cancel

- `pause` is valid in `RUNNING`.
  It sets `pause_requested`.
  At the next step boundary the state becomes `PAUSED`, and an in-flight activity (including its retries) finishes first.
  A second `pause` while `pause_requested` is set is accepted and changes nothing.
  `resume` returns to `RUNNING` at `current_step`.
- `cancel` is valid in every state a run has not ended in, `FAILED` included.
- Short activities (tracker, code host, plan LLM) use `cancellation_type=ABANDON`, so cancel stops waiting at once and the run ends in `CANCELLED` even mid-retry.
  The abandoned call may still finish upstream, and its result is discarded.
- The `implement` activity uses `TRY_CANCEL` with a heartbeat on every poll (3s) and a 10s heartbeat timeout.
  The SDK throttles heartbeats to a fraction of that timeout, so cancellation reaches the activity within about 10 seconds.
  The workflow stops waiting at once, and the activity receives the cancellation at its next heartbeat and calls `DELETE /jobs/{id}` on the runner, which kills the harness process.
  The original design abandoned the call, which would leave a multi-minute agent running on the GPU.
- The runner also kills any job whose poller has been silent for 300 seconds, so a dead worker does not leave an orphan process.
  The grace is longer than the heartbeat timeout plus a worker restart, so a short outage does not kill a healthy job.
- `sync_tracker_status` calls are awaited in order and never run fire-and-forget, so two writes for one run do not overlap.
  A cancel sets the state to `CANCELLED` at once, and abandons the retries of any sync that is pending.
  The workflow then sends the final `ready` sync once, in a cancellation-shielded step with a single attempt and the 10s node timeout, and ends after it.
  If the tracker is down at that moment the sync fails, the run is still `CANCELLED`, and the run page shows a mismatch and a Reapply status button (see Web app).
- A cancelled run sets the issue back to `ready`.

### Inference limit pause

- The gateway keeps a one-minute token window, a request concurrency cap and a `blocked_until` time (see Guardrails on local inference).
- Each model-using activity first reads the gateway `GET /status`.
  If `blocked_until` is in the future it raises a non-retryable `ApplicationError(type="LlmRateLimited")` carrying `blocked_until`, without calling the model.
  A 429 from the gateway during a call does the same when the status then shows `blocked_until`.
- A run that gets `LlmRateLimited` goes to `PAUSED` with `pause: {reason: "rate_limit", resume_after}`.
  `resume` is rejected with `rate_limited` before `resume_after`.
  After it, the user presses Resume and the step repeats and asks again.
- A run at a gate or in a non-model step is not interrupted until it reaches a model call.
  A call in flight finishes.
  A running harness job is the exception: the gateway refuses its next call, the job ends `interrupted` with `reason: rate_limit`, and the run pauses.
- New starts are refused with `429 llm_limit` while `blocked_until` is in the future.
- The limit protects the shared inference capacity, which for local inference is one GPU, and keeps one run from starving another.

### Retries

| Activities | Policy | Non-retryable |
|---|---|---|
| `llm_plan` | initial 2s, x2, max interval 30s, 5 attempts, start-to-close `SFCT_LLM_PLAN_TIMEOUT_S` (default 300, above the gateway's 120s queue wait plus a plan generation) | 400, 401, invalid request, `LlmRateLimited` |
| `implement` | initial 10s, x2, max interval 60s, 4 attempts, 10s heartbeat timeout, start-to-close `SFCT_HARNESS_TIMEOUT_S` (default 900) plus 300s for clone and push | Job outcomes are results, never errors. Only infrastructure failures are retried: runner unreachable, a 5xx, a 404 for an unknown job after a runner restart, and a job reported `lost`. |
| tracker, code host, `get_digest`, `sync_tracker_status` | initial 3s, x2, max interval 20s, 5 attempts, 45s start-to-close | 404, 401, 422, other 4xx except 408 and 429 |

- When attempts are exhausted the run goes to `FAILED` with `error.step` and `error.message`, and waits for a restart or a cancel.
- A non-retryable error fails fast to `FAILED`, except `LlmRateLimited`, which pauses the run (see Inference limit pause), and the budget refusal, which gives `BUDGET_EXCEEDED`.
- A harness job that ends `failed` (for example `no_changes`) is a result.
  The workflow charges its usage, then puts the run in `FAILED` with a plain-language message.
  Decision O6 covers whether to retry once automatically.

### Determinism and durability

- The workflow uses `workflow.now()` and no I/O.
  All I/O is in activities.
- Stopping the worker mid-run and restarting it resumes the run.
  This is the durability demo.
- Runner workspaces are disposable.
  The remote branch is the only state that matters, so a `lost` job restarts from the branch tip.

## Agent process

This section records the logical process the agent follows from a ticket to a merge request that is ready for review.
It adds no agent, no per-step workflow and no service.
It names what the one `TicketToMrWorkflow` does, plus two additions: a CI watch, and restart from a failed step.
Each extra step is more state to test and validate with no guarantee of a better result, so a step is added only to prevent a failure that has been seen.

### Scope and assumptions

- One tracker and one code host are active at a time (`SFCT_TRACKER_BACKEND`, `SFCT_CODEHOST_BACKEND`).
- One project is configured, and it is a polyglot monorepo for a multi-tenant cloud platform.
  Only the code host settings and the runner's clone URL name it, so a group of projects or a project per ticket can be added later by letting the run input carry a project reference that those two resolve.
  That is not built here.
- Monorepo assumptions:
  - A ticket does not name a code area.
    The agent explores from the repo digest (`get_digest`) and its own search, because the repo is too large to read whole.
  - The tree holds many languages and toolchains, so the process assumes none.
    The checks to run are found in the repo, not configured here.
  - Instruction files may sit at the root and in each area (`AGENTS.md`, `CLAUDE.md`, `CONTRIBUTING.md`), and the harness reads them.
  - The repo's own CI is the final check, and it can be slow, which is why the workflow watches it.

### Harness and model choice

There are three harnesses.

| Harness | What it is |
|---|---|
| `fake` | Canned patches, no model. `mock` profile and CI. |
| `local` | Planned, not built yet. Claude Code wrapped around a local Ollama model. Today `claude_code` is the only built-in name and it covers the Ollama path the live profile runs. |
| `claude_code` | Claude Code on Anthropic models through an API key, held by the gateway. Never a subscription: the Subscription guard stays. |

- `local` and `claude_code` will be one adapter with two model paths, so the adapter table in Adapters keeps one real adapter.
- The user picks the harness and the model for each run from a short list that the deployment configures, with the deployment default preselected.
  The choice is run input and the run records it, so it is not an env change and a restart.
- Plan and implement keep their own model, as today.
  The harness choice applies to the implement step and the CI fix jobs.

### Steps and states

Each step keeps its own state in the one workflow: a row in `steps` with `status`, `attempts`, `iteration`, `last_error` and its inputs.
The run state is read off the current step's row, and nothing else holds state.

| Step | Does | Pauses or waits | Fails |
|---|---|---|---|
| `fetch_ticket` | Reads the ticket from the tracker | Pause at the step boundary | A non-retryable port error, or retries exhausted |
| `plan` | Plan call with the repo digest | `AWAITING_ANSWER` when it asks questions. `PAUSED` on an inference rate limit. | As `fetch_ticket`, or `BUDGET_EXCEEDED` |
| `approve_plan` | Human gate | `AWAITING_PLAN_APPROVAL`, no timeout | Never fails. Reject loops to `plan`. |
| `implement` | One harness job (see below) | `AWAITING_ANSWER` on `needs_input`. `PAUSED` on `interrupted` for a rate limit. | `failed` result, or infrastructure retries exhausted. `BUDGET_EXCEEDED` on `interrupted` for budget. |
| `open_mr` | Opens the MR for the branch | Pause at the step boundary | Port error, retries exhausted |
| `watch_ci` | Polls the MR's CI, and starts a fix job when it fails | Waits on a timer between polls | Attempts exhausted, or CI never finishes |
| `review_mr` | Human gate | `AWAITING_MR_REVIEW`, no timeout | Never fails. Request changes loops to `implement`, then `watch_ci`. |
| `comment` | Posts the MR link and a summary, then the final tracker sync | Pause at the step boundary | Port error, retries exhausted |

- A pause for a rate limit, a gate, a question or a budget is a wait, and it resumes from the same step with the action that the state table lists.
- A failure is a step row with `status: failed`, and the run goes to `FAILED` with `error.step` and `error.message`.
- `watch_ci` is a new `Step` value.
  A CI fix is an `implement` row with the next `iteration`, so the step list does not grow beyond that one entry.

### Restart from the failed step

Change: `FAILED` is no longer terminal.
A failed run waits for one of two actions, `restart` or `cancel`.

- `restart` is a new action, valid only in `FAILED`, with no payload.
  The update validator rejects it elsewhere with `invalid_state`.
- The workflow appends a new row for `error.step` with the next `iteration` and continues from it.
  Rows that are `done` do not run again, and their outputs stay: the approved plan, the branch and the MR.
- The restart is safe because the writes are already idempotent: the branch tip's `Job-Id` trailer, `open_mr` per branch and the comment marker.
- A restart does not reset the budget.
  If the phase allowance has run out, the run goes to `BUDGET_EXCEEDED`, where Extend applies.
  A restart of `watch_ci` gets a fresh set of fix attempts.
- A `FAILED` run counts as open: it is in `GET /runs/active` and a new run for its ticket is refused with `ticket_busy`.
  The user restarts it or cancels it first.
- The tracker shows `failed` while the run is in `FAILED`, and `running` again after a restart.

As built:

- The failed step loops in place.
  The step that failed ends its row `failed`, sets `FAILED` and `error`, syncs the tracker, and waits for `restart`.
  It then clears `error`, syncs `running`, and runs the same step again as a new row, so every value the flow holds (the ticket, the plan, the branch, the MR) is the one it had.
- `error` is cleared by a restart and by a cancel, and the failed step row keeps its `last_error`.
- `restart` is gated by `workflow.patched("restart")`.
  A run that began before it ended in `FAILED` as before, so a history recorded earlier still replays.
- The wrapper adds `restart` to its list of actions and the web app adds it to `GateAction`.
  n8n `api-run-action` passes the action name through, so it needed no change.
- The run page keeps polling a `FAILED` run, and the header's Cancel run button stays off it, because the action panel carries its own Cancel.

The state table changes in these places: the `RunState` comment, the action list in Contract 1 and the update in Contract 4, the expected-status table, the action panel (`FAILED` gets Restart and Cancel), and the Non-Goals and Out of Scope entries that called a failed run terminal.

### The implement job

Implementation is one harness job.
There is no separate reviewer, test runner or docs agent, and Falanx is not used for review.
The job prompt asks the harness, in order, to:

1. Make the change from the approved plan.
2. Review its own diff against the plan and the acceptance criteria, and fix what it finds.
3. Verify with the repo's own checks.
   It finds them from the instructions files and the task runner of the area it touched (a `Makefile`, `justfile`, `package.json` scripts and the like), runs the narrowest checks that cover the change, and fixes failures.
   It does not invent a command.
4. Update docs where the change makes them wrong, at its own discretion.
5. Finish with a summary that says what changed, which checks ran and how they ended, and what it could not verify.

- No new outcome: the job still ends `done`, `needs_input`, `failed` or `interrupted`.
- A job that ends `done` with a check it could not pass says so in its summary, which goes into the MR body, and CI is the backstop.
- The review and the checks spend the job's allowance, so a budget stop applies to them.

### CI watch and fix

After `open_mr` the workflow watches the MR's CI before the human gate, so a person reviews a green MR.

- `watch_ci` reads `Mr.ci` through `codehost-get-mr`, with a workflow timer between polls (`SFCT_CI_POLL_S`).
- `passing` or no CI at all (`ci` absent) goes on to `review_mr`.
- `pending` keeps waiting, up to `SFCT_CI_WAIT_S`, after which the step fails with "CI did not finish".
- `failing` starts a fix job when fewer than `SFCT_CI_FIX_ATTEMPTS` (default 2) have run since the step began.
  It is the same harness and model as the run, on the same branch, with the failing check and its log excerpt as feedback and the instruction to continue from the existing commits.
  The push triggers new CI, `comment_mr` says what changed, and the step polls again.
- When the attempts are spent and CI still fails, the step fails and the run is `FAILED`, restartable.
- Fix jobs draw on the implement allowance, so `BUDGET_EXCEEDED` and rate-limit pauses apply to them like to any job.
- The tracker stays `running` while the CI is watched, because the MR is open and the work is not yet with a person.

### Jira and state in labels

- Jira is reached through `acli`, behind the tracker port, so the workflow does not know it.
- It is opt-in by a label: only tickets that carry it are listed, and a write to a ticket without it is refused.
- The run state is carried in labels, one at a time, like the `agent:*` labels on GitHub.
  The Jira workflow status is moved only when a status map is configured, which is off by default.

### Decisions and open questions

Settled:

- One tracker and one code host are active at a time.
- One configured project, a polyglot monorepo for a multi-tenant cloud platform, shaped so a group or per-ticket project can be added later.
- Harnesses are `fake`, `local` and `claude_code`, with an API key and never a subscription, and the user picks the harness and model per run from a short list.
- Implementation is one harness job that reviews its own diff, verifies with the repo's checks, and updates docs at its own discretion.
- The workflow watches CI after the MR opens, and the same harness fixes failures in a bounded number of attempts.
- Each step keeps its own state in the one workflow, and a failed run restarts from its failed step.
- Falanx is not used for review.
- Jira through `acli`, with an opt-in label and state in labels.

Open:

- How a ticket points at a code area.
  The default is that the agent explores.
  A ticket could carry optional hint paths, which `get_digest` already accepts.
- The list of harness and model pairs, and which one is the default (issue #26).
- How CI failure text reaches the harness when a code host reports only a status.
  GitLab and GitHub both have job logs, but `Mr.ci` carries no excerpt yet.
- The defaults for CI fix attempts and wait time are guesses to tune on the first runs.

## The implement step

### Why a harness

A single chat completion cannot do real work on a real repo.
The model has to read files it was not given, edit several of them, run the tests and react to the output.
That needs a tool-using coding agent working in a checkout.
So `implement` becomes a job on the agent runner, which wraps a harness.

### Runner and job contract

The worker starts a job, polls it, and may cancel it.

- `POST /jobs` with `{job_id, run_id, repo: {base, branch}, ticket: Ticket, plan_md, feedback?, answers?, allow_questions, limits: {max_tokens, timeout_s}}`.
  `job_id` is `<run_id>-implement-<iteration>` of the `implement` row.
  A retried activity attempt reuses it, and an Extend, Resume or rework starts a new row, so a new id.
  The runner reads the git remote from its own `SFCT_GIT_CLONE_URL`, so `repo` carries only the base and the branch.
  A start whose `job_id` already has a stored result (`done`, `needs_input`, `failed`, `interrupted` or `cancelled`) returns that result and does not run the harness again.
  A start for a job in state `lost` runs it again from the branch tip.
- `GET /jobs/{job_id}` returns `{state: queued|running|done|lost|cancelled, progress?: {turns, tokens_so_far, last_tool}, result?: JobResult}`.
- `DELETE /jobs/{job_id}` cancels the job and kills the harness process.
- `limits.timeout_s` is the wall clock for the harness process alone (the worker sets it from `SFCT_HARNESS_TIMEOUT_S`, default 900).
  The runner enforces it and reports `failed` with `reason: timeout`, so it always fires before the activity's own start-to-close, which is that value plus 300s for clone and push.
- Job state and results are stored on a runner volume, so a finished job survives a runner restart.
  A job that was running when the runner died is `lost`.
  A job killed because its poller went silent is also `lost`, pushes nothing, and keeps its directory for 24 hours.
  A new start for that `job_id` first checks the branch tip for its `Job-Id` trailer (a crash between the push and the stored result), and otherwise runs again from the branch tip.
- Every published commit carries a `Job-Id: <job_id>` trailer.
  If a start finds the branch tip already carries that trailer, the runner returns that commit as the result and does not run the harness.
  This covers a result lost between the push and the poll, and keeps a retry from failing with `no_changes` on work that is already pushed.

The agent edits files it controls, including `.git`.
A hook or git setting planted there would run with the runner's rights if the runner ran git in that directory.
So the runner never runs git in the agent's workspace:

1. Clone the branch (creating it from the base if absent) into a publish directory, with the credential supplied to that one git command through an inline `-c credential.helper=...` setting, so it is not written to any config file.
   Then make the agent workspace as a local clone of the publish directory with its remote removed, so the workspace never holds the credential or the remote URL.
2. Run the harness in the agent workspace as an unprivileged user (uid 10002, `SFCT_HARNESS_UID`), with an environment that holds no `SFCT_GIT_TOKEN`, no `SFCT_INTEGRATION_KEY`, and on the Haiku path only a placeholder key once the gateway exists.
   The runner container starts as root with every capability dropped except `SETUID`, `SETGID`, `CHOWN`, `DAC_OVERRIDE`, `FOWNER` and `KILL` and with `no-new-privileges`, chowns the workspace to the harness user, and starts the harness in its own process group as that user, so the harness cannot read the runner's own environment (`/proc/1/environ`), where the git token lives.
   The harness's own config and caches go in `harness-home/` beside the workspace, so none of it is published.
3. Copy the agent workspace into the publish directory as regular files only: no `.git`, new or changed symlinks rejected, deletions mirrored.
4. In the publish directory, with hooks disabled (`core.hooksPath=/dev/null`) and no system or user git config, compute `files_changed` from `git diff --stat`, commit with a fixed message and the `Job-Id` trailer, and push.
   The token is used by the runner's own git commands in steps 1 and 4 only, never by a process the agent controls.
5. Never discard work.
   Any outcome with changes (`done`, `interrupted`, a harness timeout, or a `failed` run that edited files) is committed as work in progress and pushed.
   `no_changes` applies only when the harness finished normally and the branch tip does not differ from the base.
   An `interrupted` job keeps its outcome whether or not it changed files, and an extension job that adds nothing to its earlier commits is `done` with the existing tip.
   A failed run therefore leaves an `agent/*` branch behind, which is harmless and listed under Rollback.
6. Push is tried three times with backoff, and a rejected credential is not retried.
   If it fails the outcome is `failed` with `reason: git_failed` and the git message, and the job directory is kept for 24 hours so a person can recover the edits.
   A clone failure in step 1 gives the same outcome with nothing to keep.
   Otherwise the workspace and publish directory are deleted.

Harness adapter contract (the Python interface every adapter implements):

| | Fields |
|---|---|
| Input | `workspace` path, `task {ticket, plan_md, feedback?, answers?, allow_questions}`, `limits {max_tokens, timeout_s}`, `model`, `base_url`, a `progress` callback |
| Output | `outcome: done \| needs_input \| failed \| interrupted`, `summary`, `questions?`, `failure? {reason: no_changes \| timeout \| budget \| rate_limit \| git_failed \| harness_error, message}` (the reason of a `failed` or `interrupted` outcome), `usage {input_tokens, output_tokens, requests, model}`, `cost_usd?`, `log_tail` |

The job result (`JobResult`) is the adapter output plus what the runner adds: `branch`, `commit_sha`, `commit_count` (commits on the branch ahead of the base), `files_changed: [{path, additions, deletions}]`.
Its `usage` is the harness report.
The `implement` activity holds the integration key and the runner does not, so the activity reads the gateway's `GET /runs/<run_id>/usage?job_id=<job_id>` after the job returns.
When the ledger has rows for that job, they replace the harness report in the result the workflow sees.
The activity returns every outcome to the workflow as a normal result, never as an error.
The workflow maps it like this:

| Outcome | Reason | Run goes to |
|---|---|---|
| `done` | - | `open_mr` |
| `needs_input` | - | `AWAITING_ANSWER` |
| `interrupted` | `budget` | `BUDGET_EXCEEDED` |
| `interrupted` | `rate_limit` | `PAUSED` |
| `failed` | `no_changes`, `timeout`, `git_failed`, `harness_error` | `FAILED`, with the work in progress already pushed where there was any |

A `needs_input` result is only valid while `allow_questions` is true.
After the second round the runner tells the harness to state its assumptions, and treats a further `needs_input` as `done` with the assumptions in the summary.
The workflow charges `usage` to the budget before it acts on the outcome, then passes `branch` and `summary` to `open_mr` on `done`.
Only infrastructure failures are activity errors.

Security notes, since issue text is untrusted input to an agent:

- The agent runs as an unprivileged user in a throwaway workspace, with a tool allow-list (read, search, edit, write, and a test command) and not a "skip all permissions" mode.
  Claude Code's `dontAsk` mode denies everything the list does not name, and still allows its own read-only shell commands such as `ls`.
- The runner is on `agent-net` only, so the agent cannot reach n8n or Temporal, and it holds no integration key.
  The wrapper is on `agent-net` too, but every route of it needs the integration key.
  It can reach the code host and the gateway's model endpoint.
  The gateway's admin endpoints need the integration key, which the agent does not have.
- The git token is used only by the runner's clone and push of the publish directory, with hooks disabled (see the steps above).
  It is never in the environment of any process the agent can influence.
- Enable branch protection on the sandbox repo's default branch (require a pull request), so even a leaked token cannot push to it.
  The `local` code host has no token, so its protection is file permissions and a `pre-receive` hook (see the `local-backend` service).
- A tricked agent can still burn tokens up to its job allowance and write a bad diff.
  It cannot merge, and a person reads the PR.
- The sandbox repo is private and its issue authors are trusted.
  The PoC does not support public repos for that reason.

### Adapters

| Adapter | What it is | When |
|---|---|---|
| `claude_code` | Runs `claude -p --output-format stream-json --verbose` in the workspace, with `--permission-mode dontAsk`, an explicit tool allow-list and a dummy key pointing at the model server. It maps each event of the stream onto the neutral trace (see "Tool-call trace"), and usage and turns come from the final `result` event. Its `total_cost_usd` is kept only for an `anthropic/` model, because Claude Code prices an unknown local model at a made-up rate. | Built, and the default for both paths below |
| `tool_loop` | Our own loop of about 150 lines: `list_files`, `read_file`, `replace_in_file`, `write_file`, `run_tests`, `finish`, driven through the Messages API | Not built: the spike showed Claude Code drives the default model. `SFCT_HARNESS=tool_loop` is refused with that message. |
| `fake` | Applies the canned patch for the ticket (`canned-patches/<ticket_id>.patch`, checked in next to the seeds, for live and mock seeds alike) and returns a canned summary, with no model. The first job on a branch applies the patch. A later job on the same branch (rework or Extend) adds one more commit: the rest of a split patch, or a note file quoting the feedback. A `sim:` scenario only changes its behaviour. | `mock` profile, CI, and slice 4 on `live` |

The adapter contract below is the extension point for a new harness, and the bar for making one built in is in Providers.

### Tool-call trace

The run page shows what the agent did, so every adapter maps its own events onto one neutral trace.
An adapter hands the runner what it saw, and the runner's trace sink numbers it, stamps it, bounds it and redacts it, so no adapter can forget to.

- Entry: `{seq, kind: tool_call | tool_result | text, tool, category: read | edit | write | bash | search | other, summary, args, result, ok, ts, ref}`.
  A `tool_result` carries `ref`, the `seq` of the call it answers, and `ok: false` when the tool failed or was denied.
  `text` is a remark of the model between calls.
- Bounds: `summary` 160 characters, each argument 500, `result` 2,000 (cut with a "N more characters" note), and 500 entries per job (later ones are counted and not kept).
  Known secret values (the git token and any secret-named variable of the runner) and well-known token shapes (`ghp_`, `github_pat_`, `glpat-`, `sk-ant-`, bearer and basic credentials) are replaced by `***` before an entry is stored.
- The runner appends each entry to `trace.jsonl` in the job's directory as it arrives, so a running job can be followed, and serves `GET /jobs/{job_id}/trace` as `{job_id, entries}`.
  `JobResult` gains `turns` and `tool_calls`.
- The workflow keeps no trace.
  Its `implement` row has `detail {job_id, model, input_tokens, output_tokens, turns, tool_calls}` (the `job_id` is set when the row is created, so a live run can be followed), and the `plan` row has `detail {model, input_tokens, output_tokens}`.
  The wrapper's `GET /runs/{id}/trace` finds the row's `job_id` and asks the runner, and the run page fetches it only when the list is opened.
- The run page shows the model on every step that used one, and for the implement step a folded "Tool calls (N)" list in an "Agent activity" card, each call expandable to its arguments and its truncated output.

### Subscription guard

The product agent never runs on the user's Claude subscription.
The runner builds the harness environment from nothing (`PATH`, `HOME`, `LANG`, the base URL and a key), so a token in the runner's own environment is not passed on, but it would still be a mistake worth refusing.

- An OAuth token (`CLAUDE_CODE_OAUTH_TOKEN`, or any variable whose value contains `sk-ant-oat`) is always refused.
- A real Anthropic key (`sk-ant-...`) in `ANTHROPIC_API_KEY` is refused unless `SFCT_MODEL_IMPLEMENT` is an `anthropic/` model, which is the deliberate Haiku switch.
  A real key in `ANTHROPIC_AUTH_TOKEN` is always refused.
- The runner applies the guard at startup and again to the environment it built for each job.
  It stays up when it refuses: `GET /healthz` answers `503 {status: "refused", error: "subscription_guard", message}` and `POST /jobs` answers `403` with the same error.
  The wrapper's `POST /runs` reads the runner's health and answers `409 {error: "harness_refused", message}` without creating a run, and the Start page shows the message.
  An unreachable runner does not block a start, because the worker already retries an unreachable one.
- `scripts/stack.sh up` refuses earlier, from the shell and the env files, and the compose file passes `CLAUDE_CODE_OAUTH_TOKEN`, `ANTHROPIC_AUTH_TOKEN` and `ANTHROPIC_API_KEY` to the runner so that a token left in `.env` reaches the guard instead of being silently dropped.

### Local-model-first path and the Haiku switch

- Local path: `SFCT_HARNESS=claude_code`, `SFCT_MODEL_IMPLEMENT=ollama/<an Ollama coder model>`, and the base URL pointing at Ollama's Anthropic-compatible `/v1/messages` (directly until the gateway exists, through it after).
  Ollama has served that endpoint since 0.14, and its documented Claude Code setup is `ANTHROPIC_BASE_URL=http://<host>:11434` with a placeholder `ANTHROPIC_AUTH_TOKEN`.
  Its docs list `tool_choice`, `cache_control` and `count_tokens` as unsupported.
  Ollama's Claude Code material recommends a long context (32K tokens or more), so the Ollama service sets a context length in that range.
  The spike confirms the figure.
- Haiku path: the same adapter with `SFCT_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5` (the current Haiku id), `--effort low`, `ANTHROPIC_API_KEY` in the runner env, and the base URL back at Anthropic (through the gateway, so it is counted).
  The token allowance is the only cap, because a dollar cap is a non-goal.
  It is switched by env, with no code change.
  Moving between the two paths is `SFCT_MODEL_IMPLEMENT`, plus `SFCT_MODEL_PLAN` if the plan should move too, plus the key (decision O10 covers how Claude Code authenticates).
  The real key must not sit in the harness environment.
  Until the gateway exists, use a spend-capped key and accept that the agent can read it.
  Once the gateway is in the path it holds the real key and the harness gets a placeholder.
- Flag availability is version dependent.
  The Claude Code CLI on the author's machine (2.1.300) lists `--effort`, `--output-format`, `--max-budget-usd`, `--allowedTools`, `--no-session-persistence`, `--append-system-prompt` and `--bare`, and does not list `--max-turns`.
  `--max-budget-usd` is not used, because a dollar cap is a non-goal.
  The runner therefore enforces a wall-clock timeout itself, and the gateway enforces token caps.
  The spike pins the flags that work.
- Claude Code's system prompt and tool definitions are large.
  On a small local model that costs context and tool-call reliability, which is the main risk the spike measures.

### Feasibility spike

The spike is the first deliverable, before any slice that depends on the harness.
It is time-boxed to one working day and ends with a recorded decision, appended to this spec as "Observed results (spike)".

Test setup: the runner image, a throwaway sandbox repo checkout (a local bare repo is enough for most checks), one small seeded issue (one file, one function, under 30 changed lines, with a verification command), and Ollama on the author's machine.

The spike must prove, on that one issue:

1. A local model, driven by Claude Code through Ollama's Anthropic endpoint, makes at least three consecutive valid tool calls (read, edit, run tests) in the workspace.
2. Across 5 attempts per candidate model, the number that produce a non-empty diff, and the number whose diff passes the verification command.
   Proposed bar to continue with this path: a non-empty diff in at least 3 of 5, and a passing diff in at least 1 of 5.
   Adjust the bar at the start and write it down.
3. The cost: wall time, turns, input and output tokens as the harness reports them and as Ollama reports them, and the context length used.
   These set the preset sizes (O5).
4. The result maps onto the job contract: summary, files changed, usage.
5. The runner can commit and push the branch to the sandbox repo, and a pull request can be opened for it with the GitHub REST API (by hand with `curl` at this stage).
6. Cancel: killing the process mid-run leaves no orphan process and frees the GPU.
   Check it direct and behind a minimal pass-through proxy, to confirm that a client disconnect frees the Ollama slot.
   Also check that a model call that stalls with no bytes for minutes is ended by an idle timeout (the gateway's `SFCT_INFERENCE_UPSTREAM_TIMEOUT_S` or the runner's wall clock), because local models are known to hang.
7. Failure behaviour: what Claude Code does when the base URL answers 429 and when it answers a terminal 4xx.
   This decides which status the gateway uses to stop a run (guardrails slice).
   Also check that a path prefix on the base URL (`/run/<run_id>`) reaches the gateway, and whether a custom request header can be set.
8. A baseline with `claude-haiku-5-5` and `--effort low` on the same issue, for tokens, cost and pass rate.
9. Whether the plan step can stay a plain chat completion with a repo digest (decision O4).
10. Whether Claude Code accepts a `provider/model` id as its model name (`ANTHROPIC_MODEL` or `--model`).
    If it does not, the runner passes the bare id and the allowance call carries the provider, so the gateway still routes without guessing from the id.

Candidate local models: start from what is already pulled on the author's machine (the `falanx-qwen-coder-16k`, `-32k` and `-64k` variants, `qwen2.5-14b`, `gemma4`), then `gemma4:e2b` as the floor.
Check each for the `tools` capability with `ollama show` first, since a model without it cannot drive the harness.

The author's falanx project measured local models on a 16 GB GPU (its `docs/OLLAMA.md`), and those figures are the starting point.
The spike re-measures them for this harness:

- Ollama's default context is 4096 tokens whatever the model supports, so the compose `ollama` service sets a raised server default (`OLLAMA_CONTEXT_LENGTH`), and a tag with `num_ctx` baked in (a Modelfile `PARAMETER num_ctx`) is the fallback for the host Ollama.
  The harness prompt alone is larger than 4096.
- falanx's 16k coder tag stayed 100% on the GPU and was stable.
  Its 32k tag ran about 20% on CPU with intermittent hangs, and its 64k tag was clamped to 32768.
- `gemma4:e2b` once hung indefinitely, so a stalled call is a real failure mode, which is why the gateway has an upstream idle timeout.
- Non-reasoning coder models (qwen2.5-coder, llama3.1) gave better structured output than reasoning ones, whose `<think>` text appears inline on the OpenAI-compatible endpoint.
  Check what the Anthropic endpoint does.
- falanx also recorded local models failing a real agent path with "no JSON object in agent response", which is the same risk this spike measures.

State plainly what the spike may find: small local models often fail real edits, loop on tool calls, or break the tool-call format.
That is why seeded issues stay small, why the Haiku switch exists, and why `tool_loop` is the fallback.
If no local model clears the bar, the recommendation is to keep the local path for the plan step and the pipeline demo, run implement on Haiku by default, and record that as the finding.

## GitHub backend

### Sandbox repo and token

- One repo per deployment, named by `SFCT_GITHUB_REPO=owner/name`.
  The name and the token are an Open decision for the captain (O1).
- Recommended token: a fine-grained personal access token limited to the sandbox repo, with Contents read and write, Issues read and write, Pull requests read and write, and Metadata read.
  No Actions, Administration or Workflows permission, so an agent push that touches `.github/workflows` is rejected.
- The token lives in `stacks/ticket-agent/.env` (gitignored).
  The deploy script copies it into the n8n `GitHub Token` credential.
  The runner receives it as `SFCT_GIT_TOKEN` and uses it for git through a credential helper, so it is never written into `.git/config` or the environment of the harness.
- The repo is created by the captain, not by this PoC, and holds a small Python package with a pytest suite so the runner image can run the tests (O7).
  The package source is checked into this repo at `seeds/sandbox-package/` (slice 4) and is the single source.
  The captain's repo, the `mock` bare remote and the local bare repo (slice 9) are all created from it, and the live seeds and canned patches are written against it.

### Labels

A single `agent:*` label on an issue is its `TicketStatus`.

| Label | `TicketStatus` | Set by | Meaning |
|---|---|---|---|
| `agent:ready` | `ready` | A person (or a cancelled run) | Pickable: appears on the Start page |
| `agent:running` | `running` | The run | The agent is working |
| `agent:needs-input` | `needs-input` | The run | Waiting for the plan decision or an answer. A paused run or a budget stop keeps its earlier label. |
| `agent:in-review` | `in-review` | The run | A PR is open and waiting at the MR gate |
| `agent:done` | `done` | The run | The run completed and the PR is open |
| `agent:failed` | `failed` | The run | The run failed. A person relabels `agent:ready` to try again. |

- Optional display labels are read when present: `project:<name>`, `type:<name>`, `priority:<name>` become `project`, `type` and `priority`.
  Other labels pass through in `labels`.
- `tracker-set-status` reads the issue's labels once, adds the new label, then removes only the other `agent:*` labels that were present, so an issue is never without a status and the operation stays within four calls.
  Removing a label that is absent (404) is ignored.
- The labels are created by the seed script (`POST /repos/{r}/labels`, ignoring "already exists").

### Board vocabulary and dogfooding

The stage labels are a kanban board.
One stage label per issue is its column, and the run moves the card.
The vocabulary is generic, so the same stages describe the sandbox repo, this repo's own backlog, and a JIRA or todo backend later.

| Column | `TicketStatus` | Default label | Who moves the card out |
|---|---|---|---|
| Inbox | none | `needs-triage` | A maintainer or, later, a triage agent |
| Needs info | none | `needs-info` | The reporter |
| Ready for a human | none | `ready-for-human` | A person |
| Ready for the agent | `ready` | `agent:ready` | A person starts a run in the web app |
| Running | `running` | `agent:running` | The run |
| Needs input | `needs-input` | `agent:needs-input` | A person, at a gate or a question |
| In review | `in-review` | `agent:in-review` | A person, at the MR gate |
| Done | `done` | `agent:done` | A person merges the PR and closes the issue |
| Failed (side lane) | `failed` | `agent:failed` | A person relabels it ready, or closes it |
| Closed, not planned | none | `wontfix`, issue closed | none |

- Only the six `TicketStatus` values are in the contract (see Neutral shapes).
  The intake columns are plain labels that the tool reads through `Ticket.labels` and never writes.
- The label strings come from one mapping, with the defaults above, so a repo can rename a column without a code change.
  This repo's own backlog could map `ready` to `ready-for-agent`.
  Sandcastle keeps the same kind of mapping in `docs/agents/triage.md`, which is the convention to copy.
- Kanban rules the tool already follows:
  - One stage label at a time, because `tracker-set-status` adds the new label and removes the others.
  - A work in progress limit, which is the run-start cap and the `ticket_busy` guard.
  - Only the run moves a card between Running and In review, and it never touches the intake columns.
- Two things are flags and not columns: `blocked` (waiting on something outside the repo) and the filters below.
- Filters that group the board, none of them columns: `area:<name>` (the same names as the commit contexts in `.claude/rules/git-conventions.md`), the type (`bug`, `enhancement`, `spike`), and `automate:candidate`, which marks an issue as worth feeding to the pipeline before it is specified.
  Whether the agent or a person takes a specified issue is already decided by the Ready columns.

The pipeline, one agent role per column:

| Column | Role | Status |
|---|---|---|
| Inbox | A read-only triage agent: group duplicates, check the claims against the code, give a verdict, and move the card to a Ready column or to Needs info | Not designed here |
| Ready for the agent | This run: plan, a human gate, implement, a human gate | This spec |
| In review | A person | Person only |

Dogfooding:

- This repo's open issues are the backlog.
  Close an issue that will not amount to anything as not planned, with a one-line reason and `wontfix`.
  Keep the rest, tagged, and the tool can list them grouped by label.
- `SFCT_GITHUB_REPO` can point at this repo once the sandbox repo has proved the pipeline.
  The repo is private and its issues are written by trusted people, which the security notes assume.
  Branch protection stays on.
- Nothing is built for this now.
  Mark issues with `automate:candidate` and the labels above, and decide what to automate from the grouped list later.
- Two small changes follow when the board is built, and neither alters a contract that exists today.
  `tracker-list-issues` gains a `labels` filter and a way to list every status, and the Start page groups by a chosen label prefix (default `area:`) as it does by `project` now.

### Seeds

- A seed script (`scripts/seed-sandbox.sh`, in slice 4) creates the labels and the issues from a checked-in file, so a fresh sandbox repo is one command away.
- Live seeds are small, written against the sandbox repo's code: the `small` tickets (HOOK-102 sign webhook payloads, BILL-203 currency field, AUTH-303 login throttle, BUG-401 rounding, BUG-403 plus sign in email) and BUG-404, the vague one, which drives the clarifying-questions demo.
- The 10 medium and large tickets are mock-profile only.
  A 2B to 14B local model is not expected to finish them, and they exist to drive the budget overshoot and gate demos.
- The mock profile seeds all 16 as mock GitHub issues, numbered 1 to 16, with labels `agent:ready`, `project:<KEY>`, `type:<Type>`, `priority:<Priority>` and `sim:<profile>`.
  The old keys stay in the titles so the demos still read as before.

### Idempotency

- Labels: `tracker-set-status` converges, so a retried call is harmless.
- Comments: each carries a hidden marker `<!-- ticket-agent run=<run_id> kind=<kind> -->`.
  `kind` includes the round for per-round comments (`rework-2`), so each round gets its own comment, and a result comment (`result`) is updated in place.
  The workflow lists one page of up to 100 comments made since the run started (`since=<run start>`), finds the marker and updates the comment, or creates it, lists again, and deletes any later duplicate that carries the same marker.
  That keeps every comment operation to four calls, and a run supports up to 100 comments per issue.
  A retry that races a still-running execution therefore ends with one comment.
- Branch: `agent/<ticket_id>-<8 hex>`, per run, so two runs on one ticket never share a branch.
  Pushing the same commit is a no-op, and rework adds a commit on top.
- Pull request: `GET /pulls?head=<owner>:<branch>&state=open` first, then `POST /pulls`.
  A `422` "pull request already exists" is treated as success and re-resolved with the same lookup.
- Run start: a second run for an issue with an open run is refused with `409 ticket_busy`, on a best-effort basis (see Contract 4).

### Rate limits and failures

- Primary limit: GitHub documents 5,000 requests per hour for a user token.
  Confirm the figure for the chosen token type in slice 4.
  The run page polling is designed to stay near 360 calls per hour per open page (see Contract 1), and list and sync calls use `If-None-Match` ETags, since a `304` answer to a conditional request does not count against the primary limit.
- Secondary limits: content-creating calls (comments, PRs, labels) are made one at a time with no fan-out.
  GitHub answers a secondary limit with `403` or `429` and a message.
  `lib-integration-response` treats a `403` or `429` as a rate limit when any one of these holds: a `retry-after` header, `x-ratelimit-remaining: 0`, or a body message that contains "rate limit".
  The message check is needed because GitHub does not always send `retry-after` on a secondary limit, and the hourly budget is fine when one hits.
  The result is `{status: 429, retryable: true, retry_after_s}`, taking `retry-after` first, then the time left until `x-ratelimit-reset`, and 60 seconds otherwise.
  The activity then waits that long before retrying.
- A `401`, or a `403` with none of those three signals, is a rejected token or a missing permission.
  It is non-retryable, with the message "GitHub rejected the token or the token lacks a permission".
- A `404` on the repo or an issue is non-retryable.
- A `422` on PR creation is non-retryable unless it is the "already exists" case.
  Typical causes are no commits between base and head, or a missing branch.
- `5xx` and timeouts are retryable under the standard policy.
- The `X-GitHub-Api-Version` header is set to a pinned value in every request.
- A request to `/issues` also returns pull requests.
  `tracker-list-issues` and `tracker-get-issue` drop items that carry a `pull_request` key.
- Failure injection against the real API is not possible, so retry behaviour is tested on the `mock` profile.
  The `403_rate_limit` rule mode answers 403 with a secondary-limit message and no `retry-after`, so the case above is exercised.

## Guardrails on local inference

What from the original guardrails slice (#3) still holds:

- The three budget presets with per-phase allowances, the check before each call, usage added after it, and the Budget exceeded gate with Extend.
- Pause at the next step boundary, resume, and cancel from every state a run has not ended in.
- The shared limit UX: runs pause at their next model call, Resume is locked until the limit resets, new starts are refused.
- The retry policies, the integration error contract, and the exhausted-retries `FAILED` state.
- Worker-offline behaviour: `503 worker_unavailable` on start, a degraded `RunView`, an `UNKNOWN` row in the list, a degraded `GET /rate`.
- The Dev drawer, now mock-profile only for failure injection.

What is simplified because local models send no provider rate-limit headers:

- No `anthropic-ratelimit-*` header parsing, no `rate_limit` block in the LLM integration results, no `report_llm_limit` update, and no `LLM_MIN_TOKENS_LEFT` threshold.
  Our own counters decide when to block.
- No `RateLimiterWorkflow`.
  The run-start cap is a visibility count (Contract 4), and the inference limit is in the gateway.
- No mock token window that sends headers and 429.
  The gateway is the same code in both profiles, so the limit is tested for real.

What is new, because a harness makes many model calls inside one activity:

- The inference gateway.
  Every model consumer (the plan call and the harness) calls it instead of the model, so limits apply inside a harness run and not only between steps.
  In the guardrails slice the harness base URL and `SFCT_LLM_URL` change to the gateway.
  `int-llm-plan` and the runner then send the full `provider/model` string instead of stripping the prefix (or the bare id with the provider in the allowance call, per proof 10).
  `ANTHROPIC_API_KEY` moves from the runner env to the gateway env.
- Calls are tagged by run through the `X-Run-Id` header (n8n) or a `/run/<run_id>` path prefix (a harness that cannot add headers).
  The spike checks which the harness supports.

Gateway behaviour:

| Concern | Behaviour |
|---|---|
| Accounting | Each response's `usage` is written to a SQLite ledger: time, run id, job id, step, model, input tokens, output tokens, status. For a streamed reply the input tokens come from the `message_start` event and the output tokens from the last `message_delta` event, since the final `message_stop` event carries no usage. If the client disconnects mid-stream, the gateway aborts the upstream request, which frees the concurrency slot, and records the input count it saw plus an output estimate from the text streamed, marked `estimated`. If the upstream sends no usage at all, the whole row is estimated from text length. The ledger is the authority on spend for any job it has rows for, and a harness's own report is used only when it has none. |
| Run budget | The activity (never the runner) sets the allowance once per job: `PUT /runs/<run_id>/allowance {job_id, tokens}`, set to the workflow's `remaining`, so a later job never inherits a stale count and a retry of the same job cannot reset it. The gateway subtracts real usage after each call and, at zero, refuses the next call with a terminal 4xx chosen from the spike result. Allowances and `blocked_until` are stored with the ledger and restored after a restart. A call from a run with no allowance is refused. |
| Shared rate limit | A token-per-minute window (`SFCT_INFERENCE_TPM_LIMIT`) over all runs. Over the limit the gateway answers 429 with `retry-after` and sets `blocked_until`. |
| Concurrency | `SFCT_INFERENCE_MAX_CONCURRENT` (default 1, since local inference serves one request at a time). Extra calls queue in order for up to `SFCT_INFERENCE_QUEUE_WAIT_S` (default 120), then get 429. |
| Status and admin | `GET /status` returns `{window_tokens, tpm_limit, in_flight, queued, blocked_until}`. `PUT /limits` changes the limits at runtime for the Dev drawer. All admin endpoints (status, limits, allowance, usage) require `X-Integration-Key`. The model endpoint does not, and it is the only one the harness can reach. |
| Upstream | A provider table keyed by the prefix of the request's model id (see Model configuration): `ollama` goes to `SFCT_OLLAMA_HOST`'s `/v1/messages`, `anthropic` to the Anthropic API with `ANTHROPIC_API_KEY`, and `mock` to `SFCT_MOCK_LLM_URL`. The prefix is stripped before forwarding, and an unknown prefix is a terminal 400. A Claude edit and a local plan can therefore run side by side, and the harness never holds the real key. If the upstream sends no bytes for `SFCT_INFERENCE_UPSTREAM_TIMEOUT_S` (default 300), the gateway aborts the call with a 504, which frees the concurrency slot, because local models can hang. |

Ceiling: the ledger and the window live in one gateway process, so there is no sharing across several gateways.
That is fine for one local stack.
The ledger sits on a volume so a restart keeps history, and the window rebuilds from the last minute of rows.

## Web app

- Stack: React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query.
  Dev only: Vite proxies `/webhook` to `http://localhost`, so no CORS setup is needed.
  Production serving is out of scope.
- Polling: `GET /webhook/run` every 2s until the run ends (a `FAILED` run keeps polling), with a manual Refresh button.
  `run-sync` every 20s and on state change.
  List and rate poll at a slower interval.
- Theme (locked): dark ops console.
  Monospace, 4px radius, uppercase tracked labels, green primary, high-contrast status colours.
  Follows the system colour scheme with a light and dark toggle in the top nav.
  Comfortable density.
- A profile pill in the top nav reads from `GET /webhook/profile`, for example `LIVE · github/github · ollama/<model>` (tracker, code host, implement model) or `MOCK`.
  A demo audience can tell at a glance that the run is real.
- Screens:
  - Start: the tickets from `tracker-list-issues` (status `ready`), grouped by `project` when present, each linking to its issue.
    The budget preset chooser stays.
    Start is disabled until a preset is chosen.
    A `429` keeps the user's selections and shows the cap message.
    A `409 ticket_busy` links to the existing run.
  - Run detail: 240px timeline rail on the left, action panel on top of the main column, then a Tracker and MR strip, then meters, then tabs for the retry log and details.
  - Tracker and MR strip: the ticket status from the tracker next to the expected one, the PR link, its state and its CI status when the code host reports one, a Check now button, and, on a mismatch, a Reapply status button that writes the expected status once (never automatic).
    In sync shows a check mark.
    A mismatch shows both values and the reason it may differ.
  - Run list: the 50 most recent runs and every run still open, with status badge and spend.
- Action panel by state, always with a pre-selected default so one click moves the run on:

| State | What the user sees | Actions |
|---|---|---|
| `RUNNING` | step progress, meters ("Pausing" while `pause_requested`) | Pause, Cancel |
| `AWAITING_ANSWER` | the questions in a prompt box, one text area each | Submit (default), "Use your best judgement" chip per question, Cancel |
| `AWAITING_PLAN_APPROVAL` | plan, confidence | Approve (default, focused), Reject with feedback, Cancel |
| `AWAITING_MR_REVIEW` | PR link, summary, files changed | Approve (default), Request changes, Cancel |
| `BUDGET_EXCEEDED` | phase, spend vs allowance | Extend (pre-filled with that phase's preset allowance, default), Cancel |
| `PAUSED` | paused marker, reason, and for a rate-limit pause a countdown to `resume_after` | Resume (locked until `resume_after` for a rate-limit pause), Cancel |
| `FAILED` | error and step | Restart (default, from the failed step), Cancel |
| `CANCELLED`, `COMPLETED` | totals, PR link on completion | none |
| `UNKNOWN` | last known data and a "Worker offline" banner | none |

- Reject and Request changes open a Dialog with free text and quick chips (too vague, wrong scope, missing tests).
  A chip fills the text box.
- Narrow screens (under 720px): action panel on top, timeline collapses to an accordion, Pause and Cancel stay in a sticky bar.
- Dev drawer: a 340px right-hand Sheet.
  In `mock` it has failure toggles (target, mode, next N calls or until cleared), per-target latency sliders, a tokens-per-minute setting, reset of mock data, and links to the Temporal UI and the n8n execution list.
  In `live` it shows the tokens-per-minute setting and the links only.
- Banners: "Inference limit reached, runs pause at their next model call until HH:MM" while `rate.llm_blocked_until` is set, and "Worker offline, runs are safe" when `degraded` is true.

## Mock profile and seed data

- FastAPI service, state in SQLite on a volume.
- Mock GitHub serves only what the GitHub backend calls: `GET /repos/{r}/issues` and `/issues/{n}`, label add and remove, label create, issue comments (list, create, patch), `GET` and `POST /pulls`, `GET /pulls/{n}`, `GET /git/trees/{ref}`, `GET /contents/{path}` and `GET /readme`.
  Responses use GitHub's field names, so the same workflow JSON runs in both profiles.
- Mock pull requests are records with a head branch.
  The git remote is a bare repo on a volume that the runner pushes to.
  Nothing in the mock reads it.
- Mock LLM: `fixed` (a canned plan or a questions reply that quotes the feedback and answers) and `fail` (500).
  The ticket's `sim:<profile>` label picks scenario behaviour:
  - `ambiguous` returns `QUESTIONS` on the first plan call and a good plan after an answer.
  - `large` makes the first `fake` job on a branch commit half of a split canned patch as work in progress, report `usage` equal to its `limits.max_tokens`, and return `interrupted` with `reason: budget`, the same result a gateway refusal gives a real harness.
    The next job on that branch (after Extend) commits the rest and returns `done`.
  - `flaky-mr` answers the first `codehost-open-mr` call for each of that ticket's branches with a one-shot `500`, which stands in for the flaky MR step.
    `BILL-204` carries it, the only seed that does, and the Retrying state shows for about 3 seconds (the first retry interval) before the MR opens.
- Latency is a per-target setting (`llm`, `tracker`, `codehost`), adjustable from the Dev drawer, with `reset: true` to restore defaults.
- Failure rules are applied inside the mock, so every injected error travels the full real path (mock, n8n, activity, Temporal retry).
- The `timeout` mode holds the connection longer than the n8n HTTP node timeout (10s).
  The `int-` workflow catches it and answers `504` with the error contract.
- Descriptions, acceptance criteria, labels and priorities are written to look like real work.

## Validation

- Workflow tests with the Temporal Python time-skipping test environment and fake activities: happy path through both gates, plan reject loop, MR change loop, question rounds (answer, round cap, wrong ids rejected), budget exceed and extend, budget exceed and cancel, retryable and non-retryable failures, pause and resume, cancel from each state, cancel during an `implement` poll (the activity receives the cancellation), pause requested during an activity, an action in the wrong state rejected as `invalid_state`, a restart from each failing step (fetch ticket, plan, implement, open MR, comment) that completes without repeating a done step, a restart that does not reset the budget, a failed run that is open (counted active and busy) until it is cancelled, `resume` before `resume_after` rejected, a tracker sync failure becoming a warning, and an extension that is too small re-entering `BUDGET_EXCEEDED`.
- Runner tests: the git handling against a temporary bare repo (clone, branch from base, commit, push, nothing changed gives `no_changes`, rework adds a commit, a retried `job_id` does not run twice), the adapter contract against `fake`, cancel kills the process, an orphaned job is killed after the poller goes silent, the harness environment holds no token, and with the `local` code host the harness user cannot write `SFCT_LOCAL_GIT_DIR` and a push to the base branch is rejected.
- Gateway tests: ledger rows from a plain and a streamed reply, an estimated row when usage is missing, run allowance refusal, token-window block and `blocked_until`, concurrency queue order and queue timeout, restart rebuilding the window, an unknown provider prefix refused, and a stalled upstream cut by `SFCT_INFERENCE_UPSTREAM_TIMEOUT_S`.
- Provider tests: `resolve_model` for each prefix, a keyless `ollama/` model needing no key, an `anthropic/` model with no key stopping startup with the variable named, and an unknown prefix rejected.
  `local-backend`: a json and a yaml round trip (comments kept in yaml), an atomic write, a comment marker updating in place, a hand edit picked up on the next request, an invalid item named in the error, an MR opened twice returning one record, and `merged` derived when the branch is merged into the base.
- Mock API contract tests (FastAPI test client): response shapes for the GitHub endpoints used, failure rule modes, scenario behaviour per `sim` label, reset restoring seed data, and the `timeout` mode.
- Port contract check (`scripts/check-ports.sh`): the same assertions against whichever backend is deployed.
  `tracker-get-issue` returns a `Ticket`, `tracker-set-status` converges and leaves exactly one status (one `agent:*` label on GitHub), a repeated `tracker-comment` with a marker updates and never duplicates, `codehost-open-mr` called twice returns one MR, a rate-limit response maps to a retryable 429, and an empty `X-Integration-Key` is rejected.
  The rate-limit assertion runs only against a backend that sits behind `mock-apis` failure injection, and is skipped with a printed note for `local-backend` and for `live`.
- n8n smoke script (curl): each API and integration webhook against the `mock` profile, the integration error contract, and `timeout` returning 504.
- Web: component tests for the state to action panel mapping (including `AWAITING_ANSWER`), the badge mapping, the Tracker and MR strip in sync and out of sync, and the Dev drawer per profile, plus one browser smoke test of start, approve, approve.
- `scripts/check-ticket-agent.sh` runs the full gated run on the `mock` profile and needs no GPU or network.
  A separate `scripts/check-live.sh` runs one seeded issue on the `live` profile and asserts the PR exists.
  It is manual because it needs a token and a GPU.
- Tests do not depend on wall-clock time.
  Mock latency is set to 0 in tests.

## E2E / Manual QA

Predicted outcomes, to be run and then appended as "Observed results".

Live profile, real GitHub and a local model:

| Case | Expected | Why |
|---|---|---|
| Small seeded issue, approve both gates | `COMPLETED`. A PR exists on a branch `agent/<id>-<suffix>`. The issue went `ready`, `running`, `needs-input`, `running`, `in-review`, `done`. The PR is unmerged. | The success demo |
| BUG-404 (vague) | The plan step returns questions, the run waits in `AWAITING_ANSWER`, an answer produces a plan that reflects it | Clarifying questions |
| Request changes at the MR gate | A new commit on the same branch and the same PR, `commits` is 2 | Rework |
| Relabel the issue by hand while the run is at a gate | The Tracker and MR strip shows a mismatch within 20 seconds, and the run is unaffected | Tracker is a projection |
| Close the PR on GitHub while the run is at the MR gate | The strip shows the PR as closed | Mismatch visible |
| Stop the worker mid-implement, restart within 5 minutes | The activity retries and polls the same job, which kept running, then the run goes on | Durability |
| Stop the worker mid-implement for more than 5 minutes, restart | The runner killed the orphaned job, so the retry starts it again with the same job id from the branch tip, and the run goes on | Orphan kill |
| Restart the runner mid-implement | The poll gets a `lost` job or a 404, the activity retries and starts it again from the branch tip | Runner restart |
| Cancel during implement | `CANCELLED` within about 10 seconds, the harness process gone, the issue back to `agent:ready` | `TRY_CANCEL` and kill |
| Two runs at once with one concurrent slot | Their model calls interleave, each run is slower, and neither fails | Concurrency cap |
| Lower the token window, start two runs | Both pause at their next model call, Resume is locked, new starts get `429 llm_limit`, Resume works after the reset | Shared limit |
| Start a 6th run within an hour | `429`, no run created, selections kept | Run-start cap |
| Start a run on an issue that already has one | `409 ticket_busy` | Busy guard |
| Revoke the token mid-run | A tracker or code host step fails fast with the "token rejected" message (non-retryable 401). A push ends the job `failed` with `git_failed` and the git message, with no retries. | Non-retryable 401 |

Mock profile (all run in CI without a GPU or network):

| Case | Expected | Why |
|---|---|---|
| Any small ticket, approve all gates | `COMPLETED`, a PR record in mock GitHub, labels moved, comments present | Plumbing |
| BUG-404 | `AWAITING_ANSWER`, then a good plan | Questions |
| A large ticket on 100k | `BUDGET_EXCEEDED` in implement (the `fake` harness returns `interrupted` with `reason: budget`). Extend starts a new job from the pushed work in progress and the run goes on. | Budget |
| A `sim:flaky-mr` ticket | A retry on `open_mr` (attempt 2), the run completes | One-shot 500 |
| Inject tracker 429 x3 | Retries honouring `retry_after`, then proceeds | 429 is retryable |
| Inject tracker 503 until cleared, cancel during retries | `CANCELLED` within seconds | Cancel abandons retries |
| Inject tracker 503 until cleared | Retries, then `FAILED` after 5 attempts | Retries exhausted |
| Stop the worker and watch the UI | Offline banner, `offline` badges, a start returns 503 and creates no run | Degraded reads |
| Close the tab at a gate, reopen from the run list | Gate still waiting | Durability |

### Observed results (slice 2, mock LLM backed by Ollama `gemma4:e2b`)

Run on the live stack against the real Ollama, with the web app at 1280px.

| Case | Observed |
|---|---|
| HOOK-102, 50k, approve both gates | Stopped at both gates until approved, then `COMPLETED` |
| Reject the plan with the "Too vague" chip plus detail | `plan` #2 with the feedback quoted on the row, and a different plan |
| Request changes with the "Missing tests" chip | `implement` #2 and `open_mr` #2, the same MR url, "2 commits" |
| Close the tab at the plan gate, restart the worker, reopen the run URL | Same plan and buttons, no second plan call, Approve moved the run on |
| `approve_mr` at the plan gate, a repeated approve, an action on a finished run | 409 `invalid_state` each time, run unchanged |

### Observed results (spike)

Run on 2026-10-15 on the author's machine (RTX 5060 Ti, 16 GB, Ollama 0.20.5, Claude Code 2.1.301, opencode 1.16.2, pi 1.1.0, codex 0.159.0) against a throwaway local bare repo.
The seeded issue is `truncate-suffix`: one file, one function, 4 lines added and 1 removed by a correct fix, verified by `python -m pytest -q` on the pristine tests.
The harness, the issue, the pass bar (`PASS-BAR.md`, written before the first run), the scripts and the numbers are kept as a rerunnable benchmark in `evals/harness-bench/`, and every row below is in `evals/harness-bench/results/spike-2026-10-15.jsonl`.
Usage is what Ollama reports through a pass-through proxy, not the harness's own count (they were equal where both exist).
One issue and 3 to 5 attempts per cell is a feasibility signal, not a ranking.

#### Result: go for the local implement path

`SFCT_HARNESS=claude_code` with `gemma4:latest` through Ollama's Anthropic endpoint made a diff in 5 of 5 attempts and passed the verification in 5 of 5, against a bar of 3 of 5 and 1 of 5.
Median 101 s, 6 turns, 49k input and 4.4k output tokens per run, the largest prompt of any call 7.2k tokens, the model 100% on the GPU at a 32768 context.

#### Candidate models (Claude Code, normal prompt, 5 attempts unless noted)

Pulled models were checked with `ollama show`, and only those with the `tools` capability were run.
`qwen2.5-14b` and `my-qwen` have no `tools` capability and were not run.

| Model | Context, GPU | Made a diff | Passed verify | Median wall | Median turns | Median input / output tokens | Note |
|---|---|---|---|---|---|---|---|
| `gemma4:latest` (8B) | 32768, 100% | 5/5 | 5/5 | 101 s | 6 | 49k / 4.4k | Clears the bar |
| `falanx-gemma4-128k` (5.1B) | 131072, 100% | 5/5 | 3/5 | 67 s | 4 | 35k / 4.2k | Clears the bar |
| `gemma4:e2b` (5.1B, the floor) | 32768, 100% | 5/5 | 2/5 | 61 s | 5 | 41k / 4.1k | Clears the bar, least reliable |
| `devstral:24b` (pulled for the spike) | 32768, 67% | 2/4 | 0/4 | 191 s | 4 | 25k / 0.3k | Drops: 33% of the model on the CPU, and it often prints the tool call as text. Stopped after 4 attempts |
| `falanx-qwen-coder-16k` | 16384, 100% | 0/3 | 0/3 | 192 s | 1 | 5k / 0.7k | Drops after 3 attempts: prints `<function ...>` as text, one turn, one timeout at 600 s |

The `falanx-qwen-coder-32k` and `-64k` tags and the Qwen2.5-Coder GGUF share the 16k tag's weights and chat template, so they were not run once it failed.
`qwen3:14b` was pulled and not run, and `gpt-oss:20b` could not be pulled (Ollama 0.20.5 is too old for its manifest), to keep the matrix from widening.
The extra models were pulled into a store under the spike's scratch directory and the host model store was not touched.

#### Harness by model (`gemma4:latest`)

| Harness | Attempts | Made a diff | Passed verify | Median wall | Median input / output tokens | Largest prompt | Notes |
|---|---|---|---|---|---|---|---|
| Claude Code (`claude -p`) | 5 | 5 | 5 | 101 s | 49k / 4.4k | 7.2k | Reference. 1 to 2 transparent retries per run when Ollama fails to parse a tool call |
| opencode (`opencode run --format json`) | 3 | 1 | 1 | 27 s | 39k / 0.3k | 21k | Drove it first time. The prompt is three times larger, and the model often called a tool that does not exist (`invalid`) |
| pi (`pi --mode json -p`) | 3 | 1 | 0 | 96 s | 3.3k / 1.7k | 2.6k | The smallest prompt by far. Made one edit that did not pass, and 9 retries across 3 runs |
| codex (`codex exec --json`) | 3 | 0 | 0 | 132 s | not reported | not seen | Ran against Ollama's `/v1/responses` directly. The model asks for `apply_patch`, which the router rejects, and the turn ends. Through the proxy it failed with "error sending request" and no request reached the proxy |

Each non-Claude harness got one short bounded try with default settings in throwaway config and no tuning, so these cells say "works out of the box or not", not "cannot work".
Only Claude Code is the default, because it is the only one that passed reliably, and the others stay behind the harness parameter (`evals/harness-bench/run-attempt.sh`) for a later rerun.

#### The ten proofs

| # | Proof | Result |
|---|---|---|
| 1 | At least 3 consecutive valid tool calls | `gemma4:latest`: 5 of 5 attempts (read, edit, test). `gemma4:e2b` and `falanx-gemma4-128k`: 2 of 5. The Qwen coder tags print the call as text and make none |
| 2 | Non-empty diff and passing diff out of 5 | See the candidate table. Bar (3 of 5, 1 of 5): met by the three Gemma models, not by the Qwen coder or devstral |
| 3 | Cost and context | See the tables. Preset sizing is under O5. Default Ollama context is 4096: at that setting the harness prompt was clamped to 4096 tokens and the model answered in one turn with no tool call, 0 of 3. At 8192 it passed 2 of 3, but the first call is 9.2k tokens so it is clipped. At 32768 it passed 5 of 5. With Claude Code's defaults (22 built-in tools, a user CLAUDE.md in scope) the first prompt was 17k tokens and overflowed a 16k context |
| 4 | Result maps onto the job contract | Yes. `to_job_result.py` produced `outcome: done`, the model's summary, `files_changed: [{path: textkit/text.py, additions: 4, deletions: 1}]` and `usage {input_tokens: 41825, output_tokens: 3304, requests: 7, model}` from one real attempt. A timeout, a harness error and an empty diff map to `failed` with `timeout`, `harness_error` and `no_changes` |
| 5 | Commit, push, open a PR | Done on a local bare repo: the publish directory pattern from the runner steps (no `.git` copied, hooks off, `Job-Id` trailer, push of `agent/<job_id>`), and the pushed tree passes the tests. The PR payload was built by hand and not sent: the sandbox token is pending, so the `POST /pulls` call is not yet exercised |
| 6 | Cancel and stall | Killing Claude Code mid-call, direct or behind the proxy: the GPU is idle within 0.9 to 1.0 s and no process is left in its process group. The proxy saw the client disconnect while the call was in flight and aborts upstream. A stalled call (no bytes) got a 504 from the proxy's idle timeout, but Claude Code treats 504 as retryable (7 requests in 200 s with backoff), so the runner's wall clock is what ends it, and `SIGTERM` through `timeout` left nothing running. A real Ollama hang was not reproduced, only simulated |
| 7 | 429, terminal 4xx, path prefix, custom header | See the table below. A `/run/<run_id>` prefix on `ANTHROPIC_BASE_URL` reaches the gateway as `/run/<run_id>/v1/messages`. `ANTHROPIC_CUSTOM_HEADERS` sets `X-Run-Id` and `X-Job-Id`, and both arrived. opencode and pi also carry the prefix |
| 8 | Haiku baseline | Not run, no key |
| 9 | Plan as a chat completion with a digest | Yes, with `gemma4:latest` and `gemma4:e2b`: both plans name `textkit/text.py` and `truncate`, the narrow-width case and the verify command (4 of 4 checks). Cost is 592 input and 1.4k to 2.7k output tokens. The digest was the tree, the README and the files named in the issue. `gemma4:e2b` still misread the narrow-width rule, so the plan gate stays. These models think first, so the call needs `max_tokens` of at least 4000, or the answer is empty |
| 10 | `provider/model` accepted as the model name | Yes. `ANTHROPIC_MODEL=ollama/<tag>` and `--model ollama/<tag>` are both sent verbatim in the request body (Claude Code only logs an "unrecognized model" warning). The gateway can route on the prefix as designed and strip it before forwarding |

Claude Code's failure responses (proof 7), with the base URL answering the status for every request:

| Status | Requests Claude Code made | Time to exit | What it printed |
|---|---|---|---|
| 400, 402, 403, 413, 422 | 1 (400 makes 2 at once) | under 1 s | `API Error: <status> <message>`, exit 1 |
| 401 | 11 | 181 s | `Failed to authenticate`, exit 1 |
| 429 (with or without `retry-after: 5`) | 11 | 183 to 199 s | `Request rejected (429)`, exit 1. `retry-after` is honoured for the first retries, then it backs off to about 40 s |
| 503, 529 | 11 | 185 to 189 s | `API Error: <status>`, exit 1 |

#### Harness settings that mattered

- `--permission-mode dontAsk` with an explicit `--allowedTools` list.
  The default (`auto`) added a classifier request per tool call that carried a 143k-character system prompt, 32k input tokens each, and the model was asked to judge its own calls.
- `--disable-slash-commands`, a clean `HOME` and `--tools Read,Edit,Write,Glob,Grep,Bash` cut the first prompt from 17k to 5.4k tokens.
  `--bare` goes to 1k tokens and only 3 tools (Bash, Edit, Read), and the Qwen coder model answered without calling any of them.
  The `full` mode (normal prompt, six tools) is the one measured above.
- `ANTHROPIC_API_KEY=ollama` and `ANTHROPIC_BASE_URL`, with `ANTHROPIC_MODEL` and the three `ANTHROPIC_DEFAULT_*_MODEL` variables set to the same tag so side requests do not name a Claude model Ollama does not have.
  Claude Code's `total_cost_usd` is a made-up price for an unknown model and means nothing for local inference.
- `python` is not on `PATH` here, only `python3`, which cost one failed tool call per run.
  The runner image has `python`.

#### Decisions

- **O3, default harness and model: (a).**
  `SFCT_HARNESS=claude_code`, `SFCT_MODEL_IMPLEMENT=ollama/gemma4:latest`, with the settings above and a server context of 32768.
  `gemma4:e2b` is the fast fallback (about 40% quicker, 2 of 5 verified).
  `tool_loop` is not needed now: Claude Code's 7k prompt did not overwhelm the model, so it stays a documented fallback.
  The other harnesses stay selectable through the adapter parameter.
- **O4, how the plan step sees the repo: (a).**
  A chat completion with a digest was specific enough on the seeded issue.
- **O5, preset sizes: (a), rescaled.**
  A run's implement step used 54k tokens median and 72k at most on a one-function issue, because each call resends the whole conversation (Ollama does not cache the prompt).
  The plan step used about 3k.
  So the 25k, 50k and 100k presets cannot finish a run.
  Rescale to 100k, 200k and 400k and change the split from 20 and 80 to 10 and 90.
  The slice 5 live runs measured 43k to 419k on the seeded issues ("Observed results (slice 5)"), and the presets stay.
- **O6:** unchanged, (a). The pass rate on this issue (5 of 5) does not justify an automatic retry yet.
- **Gateway stop status: 402.**
  It is the one terminal status Claude Code does not retry, exits in under a second and prints the gateway's message.
  400, 403, 413 and 422 also stop at once, but 403 prints "Failed to authenticate", and 401, 429 and every 5xx (504 included) are retried about 10 times over three minutes.
  A refused call after the allowance is spent answers 402 with a message that names the run's allowance.
  The idle timeout must not rely on a 504 stopping the harness: after the first idle timeout the gateway should answer 402 or the runner should cancel.

#### What the spike does not show

- One small issue in one repo, 5 attempts for the finalist, so the pass rate has a wide margin (5 of 5 is consistent with a true pass rate anywhere from about 50% to 100%).
  Slice 5 should run the seeded issues from `AndoNorth/ai-atm-sandbox` through the same benchmark before the demo claims more.
- Proof 8 (Haiku) was not run and proof 5's pull request call was not exercised, as stated above.
- Ollama logs `gemma4 tool call parsing failed` now and then, which breaks the stream and makes Claude Code retry once or twice.
  It recovered in every run here, but it adds time and tokens.
- The stall in proof 6 was injected with the proxy, not a real hang.
- codex through the proxy and opencode, pi and codex tuning were not pursued past their time box.

### Observed results (slice 5, live end to end)

The default stack on an RTX 5060 Ti: `SFCT_HARNESS=claude_code`, `SFCT_MODEL_IMPLEMENT=ollama/gemma4:latest`, a server context of 32768, the sandbox repo `AndoNorth/ai-atm-sandbox`, and every run started through the same API the Start page uses.
Each run was approved at the plan gate and left at the merge request gate, then its branch was cloned and the repo's tests were run on it.

The spike's bar was a non-empty diff in at least 3 of 5 attempts and tests passing in at least 1 of 5.
`gemma4:latest` met it with 5 of 5 on both (see "Observed results (spike)").
The slice's own bar is the seeded issues, run once each at the 400k preset:

| Ticket | Size | Result | Implement tokens | Time | Turns |
|---|---|---|---|---|---|
| BUG-401 (invoice total off by one cent) | small | Passes: rounds once on the total, 11 tests pass | 67k, and 126k and 322k on two earlier runs | 109 s | 10 |
| BUG-403 (plus sign in the login email) | small | Passes: 11 tests pass, the fix widens the email pattern and adds a user to the store | 43k | 67 s | 7 |
| BILL-203 (currency field and migration) | small | Fails: the two migrations and the model change are there, but 2 tests fail | 299k | 342 s | 29 |
| AUTH-303 (rate-limit login) | small | Fails: 104 lines of new code, and the agent rewrote the tests, 3 fail | 234k | 290 s | 21 |
| HOOK-102 (sign webhook payloads) | small | Fails: touches four files, and `tests/test_auth.py` no longer imports | 419k | 398 s | 48 |

So the issues that pass are the two single-function bugs, and the live seed set is those two plus BUG-404 (the vague one, for the questions slice).
The features that touch several files fail with a 4 billion parameter local model, so a small ticket is not enough: the ticket has to be one edit in one place.
`seeds/tickets.json` keeps every ticket for the mock profile, and `scripts/seed-sandbox.sh` seeds only the live set.

The proof run was started from the Start page, with a mouse: BUG-403 at the 200k preset, plan approved on the run page, 81 s of implement and 65k tokens, and a real pull request (`AndoNorth/ai-atm-sandbox` #15, open, not a draft, two files) at the merge request gate.
The run page showed the model on the plan and implement steps, and the implement step's folded "Tool calls (9)" list, where an expanded failed `Edit` showed its arguments and the tool's error.
Cancel from the page during implement ended the run in 4 s.

What else the live runs showed:

- Usage is not the spike's 54k.
  It runs from 43k for a clean fix to 419k when the agent wanders (denied shell commands, edits to tests, re-reading files), and each turn resends the conversation.
  The plan step is steady at about 830 tokens and 25 s.
  The 100k, 200k and 400k presets are kept: 400k covers every run above but one, and the 200k default overshoots on the harder tickets.
  Budget enforcement for implement is slice 7, so for now an overshoot only shows on the meter, and the run is not stopped.
- Ollama's Anthropic endpoint ignores `thinking: {type: disabled}` and `think: false` and still returns a thinking block, where the native chat endpoint and the OpenAI-compatible endpoint with `reasoning_effort: none` do disable it.
  The spike's empty plan replies came from `max_tokens` starvation, not from thinking.
  The plan call stays on `/v1/messages`, sends `thinking: disabled` (which real Claude honours) and has a cap of 4000 tokens.
- Cancel during implement: after the runner was given `CAP_KILL` the harness process was gone 2 s after the cancel and the run was `CANCELLED`.
  Before that the first attempt took 38 s and the cancel call timed out, because a root process without that capability cannot signal a process of another uid, and `_kill_group` waited on a process it could not kill.
  It now logs the refusal and waits only a bounded time.
  A cancel at the merge request gate also works: the ticket goes back to `ready` and the open step is closed as cancelled.
- The subscription guard refuses an OAuth token in the harness environment from `stack.sh` and in the runner, and a real Anthropic key unless the implement model is an `anthropic/` one (see "Subscription guard").
- The harness runs as uid 10002 with no capabilities.
  `docker exec -u 10002` could not read `/proc/1/environ` of the runner, which holds the git token.
- The Claude Code config directory had been created in the workspace, so a pull request carried its `.claude-config` files.
  It now lives beside the workspace, outside the repo.
- Claude Code in `dontAsk` mode still allows read-only shell commands such as `ls` without being listed, and the trace shows a denied or failed call with `ok: false`.
- Not exercised: the Haiku switch (`SFCT_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5`), because no API key exists here.
  It is an env change only, and the adapter passes `--effort low` for an `anthropic/` model.

### Observed results (slice 7, mock profile, canned LLM and the `fake` harness)

Every guardrail was shown on an isolated copy of the stack (`SFCT_STACK_SUFFIX=-z7`), through n8n, the way the Dev drawer drives it.
`./scripts/check-guardrails.sh` (a local check, not in CI) runs 44 checks in about 4.5 minutes, `check-ticket-agent.sh` (69 checks), `check-ports.sh` and `check-local-backends.sh` still pass, and the Python (469) and web (181) suites are green.
No real model was called, and no live profile was started.

| Acceptance item | Observed |
|---|---|
| Worker stopped: a start is a 503 and creates no run, an existing run reads degraded | The start answers `503 worker_unavailable` and the run list is unchanged. The run reads `UNKNOWN` with `degraded: true`, no gate and no rate, the list shows it with no spend, `GET /rate` still answers (marked degraded), and an action is a 503. It is noticed about 75 s after the worker stops (the age of its last poll), and the run is readable again, as it was left, once the worker is back. |
| A large ticket on 100k stops at Budget exceeded, Extend continues without redoing finished calls | The `sim:large` ticket spent exactly the implement allowance of 90,000 and stopped with the gate `{phase: implement, spent: 90000, allowance: 90000, default_extend_tokens: 90000}`. The plan row is kept (one row), Extend adds a new implement job that starts from the pushed work in progress, the merge request has 2 commits, and no second plan call is made. Cancel at the gate works. |
| A 6th start in an hour gets 429 | With the stack brought up at a cap of used + 1, the next start is `429 rate_cap` with `used`, `cap` and `retry_after_s`, and no run is created. The check scripts start many more runs than 5 an hour, so they need `SFCT_RATE_CAP_PER_HOUR=50` or more. |
| Two runs under a shared limit both pause, and Resume stays locked until the reset | With a window of 300 tokens and the model slowed, the first run finished its plan call (about 420 tokens) and the other two paused with the reason `rate_limit` and a `resume_after`. `GET /rate` showed `llm_blocked_until`, a start answered `429 llm_limit`, Resume answered `409 rate_limited` with the time, and after the window had aged out (about 60 s) both resumed and reached the plan gate. |
| A failure that outlasts 5 attempts ends FAILED, and pause shows Pausing and then PAUSED | A tracker 503 until cleared showed the retry overlay (attempt, limit, last error, next try), the run ended `FAILED` with the step and message and `attempts == 5` after about a minute, and cancel in the middle of the retries ended `CANCELLED`. Pause answered at once, the view showed `pause_requested`, and the run reached `PAUSED` with the reason `user` at the next step boundary. |
| The gateway ledger matches the reported spend | The ledger's input plus output tokens for the plan job equalled the plan spend the run reports (430). |

What the runs also showed:

- A pause asked for during the last step before a gate (the plan call, with the plan gate next) never shows as `PAUSED`: the gate already waits, so the request is dropped when the gate opens.
  Pausing while the run is still fetching the ticket or implementing is taken at the next step.
- With the worker stopped, `start` answered `409 ticket_busy` for a ticket that already had a run and only then `503`, and an update to a run with no poller on the queue was refused as `invalid_state`.
  Both are fixed: a start and an action check for a poller first and answer `503 worker_unavailable`.
- A cancel is asked, not instant, so a second run of the same ticket right after it can still be `409 ticket_busy` for a moment.
  The check script retries that start for up to 20 s, and the Start page shows the existing refusal.
- The token window counts the rows of the last 60 s of the ledger, so it survives a gateway restart.
  A window lowered to 300 while earlier calls were still inside the minute held the first run too, which is why the check waits for an empty window first.
- `<input type="number" step="1000">` with `min="1"` made the browser refuse 20000 as a value that is not on the step, so Extend did nothing.
  The step is gone, and a unit test types a custom amount.
- Looked at in a browser: the Dev drawer (inference limit, failure injection, latency, reset data), the retry notice, Pausing... and PAUSED, Budget exceeded with Extend, the inference limit refusal on the Start page, the inference limit banner and the worker offline banner.
  The drawer sits under the header and pushes the page left, so Start stays reachable with it open.
  When a run cannot be read, the page says so once and hides the empty Steps and Budget cards.
- Not exercised: a `sim:flaky-mr` fake scenario (left to slice 8), and any live model run.

### Observed results (slice 8, mock profile and the live happy path)

Everything below was shown on an isolated copy of the stack (`SFCT_STACK_SUFFIX=-q5`, shifted ports), in a browser at 1280 px and 390 px, in the dark and the light theme.

| Acceptance item | Observed |
|---|---|
| Any run can be found and reopened from the list, including one waiting at a gate | `/runs` lists every open run and the 50 most recent. A run left at the plan gate with the tab closed shows `Waiting for approval`, `At Approve plan` and its spend, and opens at the same plan with Approve and Reject. The `Needs you` chip counts it. With the worker stopped the list shows every run as `Offline` with an unknown spend, and the filter row gains an `Offline` chip. |
| Every badge is readable in both themes | The light tokens were darkened (`--s-run #09628e`, `--s-wait #875000`, `--s-pause` and `--s-cancel #525f73`, `--s-retry #994508`, `--s-budget #783cc2`, `--s-fail #b41c32`, `--s-done` and `--pri` `#0c6a41` and `#0c7a4b`) until each reaches a contrast of 4.5 on its tint over the page, card and muted backgrounds. A web test reads the tokens from `index.css` and fails on drift, and it failed against the old values. Switching the emulated system colour mode flips the app live, with the mode button at `system`. |
| No raw error code is a primary message | Every wrapper and mock error code has a plain sentence (`PLAIN_ERRORS`), and an unknown snake_case code reads `The server answered N`. A failed run reads `The run failed at Fetch ticket.` followed by the last error. The injected tracker error still reads `injected 503`, because it is the text the mock sends. |
| Someone other than the author follows the demo script cold | `docs/guides/demo-script.md` was written from the screen text and checked against it: the happy path, S0 to S12 on the mock, the file tracker with the local code host, and the narrow window. |

The live happy path (`live` profile, private Ollama with a context of 32768, the sandbox repo) followed the demo script from the Start page: the pill read `LIVE · github/github · ollama/gemma4:latest`, `#5 BUG-403` with the 200k budget planned in 25 s (850 tokens), the implement step took 105 s (95,312 tokens, 11 turns, 9 tool calls) and left a pull request with 1 commit and 2 files changed (`src/acme/auth.py`, `tests/test_auth.py`), and the run ended `Completed` with the ticket `done` and the pull request `open`, both in sync.
`verify-sandbox.sh 5` agreed with the page: label `agent:done`, one `kind=result` comment from the run, and the open pull request with the same two files.
`reset-sandbox.sh` put the sandbox back afterwards.
The file tracker with the local code host ran the same story with a hand-added ticket: the file shows `status: done` and the agent's comment naming the branch, the bare repo has the commit one ahead of `main`, and `check-local-backends.sh` and the local `check-ports.sh` pass.
`check-ticket-agent.sh`, `scripts/check.sh` (472 Python and 251 web tests) pass.

What the walkthrough also showed, and what was changed:

- `sim:flaky-mr` was added to the mock (`BILL-204`): the first `POST /pulls` for each branch answers 500, so `Open MR` retries once and the run reaches the MR gate with `open_mr` taking at least 3 seconds. `check-ticket-agent.sh` asserts it and that the run list holds the run at the gate.
- The `Waiting for your answer` badge wrapped onto two lines, the narrow list rows overlapped the badge and the spend, the narrow header crowded the logo and the profile pill, and the Dev drawer covered the header. All were fixed: nowrap badges, a one-column row, a wrapping header, a full-screen drawer below 720 px.
- A failed run that never read its ticket was titled `Starting...`, and a budget stop drew a red cross. They now read `Ticket <n>` and a coin icon in the budget colour.
- An unreadable run (worker offline) was titled with a bare `1` and its Tracker and MR card sat in the 240 px rail column. It reads `Ticket 1` and the card has the full width.
- The inference limit pauses a run at its next model call, and on the mock the implement step calls no model, so the pause shows when a plan is rejected and the plan is asked for again, not after the first plan.
- A finished ticket leaves the Start page (its status is no longer `ready`) until the mock data is reset, so a demo uses a new ticket for each story.

## Rollout / Implementation slices

Slices 1 and 2 are done.
Each new slice gets its own implementation plan, and the issues for them are written after this spec merges.

Done:

1. **Skeleton end to end** (PR #1).
   Shared network, wrapper, worker, minimal mock, n8n `runs`, `run`, `tickets` workflows, a workflow with stub steps, a bare SPA.
2. **Human gates** (#2, merged).
   As built:
   - `act` registers only the four gate actions.
     Anything else is a 400 `unknown_action` at the wrapper.
     A reject or change request needs 1 to 2000 characters of feedback, else 400 `invalid_payload`.
   - A finished run answers an action with 409 `invalid_state`, and an unknown run with 404.
   - `int-llm-plan` and `int-llm-implement` are real hops to a mock LLM backed by the host Ollama (`gemma4:e2b`, `think: false`, native `/api/chat`), with modes `pass`, `fail` and `fixed`.
     `ollama-relay` lets a container reach a loopback-only Ollama.
   - `open_mr` and `comment_ticket` are stubs.
     The stub MR is the same for every call of a run, and the commit sha changes with the diff.
   - `fetch_ticket` is a real hop through n8n to mock JIRA.

New, in order:

### Slice 3: Harness feasibility spike

- Goal: know whether a local model can drive a tool-using harness on a small issue, and pick the default harness, model, context length and preset sizes.
- Scope outline:
  - The spike described in The implement step, run on the author's machine against a throwaway repo.
  - Output is a rerunnable benchmark under `evals/harness-bench/` (the issues, the verification command, the pass bar, the scripts and a versioned results file) and an "Observed results (spike)" section appended to this spec.
    It lives in `evals/` and not `scripts/` because it is meant to be rerun against other harnesses and models.
- Acceptance outline:
  - The ten proofs are answered with numbers.
  - Decisions O3, O4 and O5 and the gateway stop status are recorded.
  - A go or no-go for the local implement path is written down.
- Depends on: nothing to start.
  Proof 5 can use a local bare repo and waits for O1 for the real sandbox repo, and proof 8 needs the captain's Anthropic key and is recorded as not run without it.
  It runs in parallel with slice 4.
- Absorbs from old #3 and #4: nothing.
  It informs the guardrail numbers.

### Slice 4: Ports, GitHub backend and git plumbing, on a canned edit

- Goal: a run produces a real, correctly labelled PR on a real sandbox repo, with the edit made by the `fake` harness, so the plumbing risk is retired before the model risk.
- Scope outline:
  - Rename the two existing `int-jira-*` webhooks to the neutral names, move the `int-*` workflows under `workflows/backends/`, and make `deploy-workflows.sh` pick the backend.
  - Build the GitHub tracker and code host workflows (all eight operations, six with no earlier workflow), and the GitHub mapping in `lib-integration-response`.
  - The agent runner with workspace and git handling and the `fake` adapter, with a canned patch next to each live seed.
  - The `ollama` service (or the relay, O2) and `int-llm-plan` calling Ollama's `/v1/messages` with the digest (`SFCT_MODEL_PLAN=ollama/<tag>`) and the server's context length set from the spike (`OLLAMA_CONTEXT_LENGTH`), so the live plan is a real model call.
    The mock LLM `pass` mode goes away here.
  - The sandbox sample package under `seeds/sandbox-package/`, the live seeds and `scripts/seed-sandbox.sh`.
  - Every published port bound to `127.0.0.1`, and the runner on its own `agent-net`.
  - `implement`, `open_mr`, `comment_ticket`, `comment_mr`, `get_digest` and `sync_tracker_status` as real activities.
    The digest is built here because the live plan call needs repo context whichever way O4 goes.
    If the spike picks O4(b), the one small workflow is dropped.
  - The neutral `Ticket` and `Mr` shapes through the wrapper, workflow and web, the `profile` and `run-sync` workflows, and the Tracker and MR strip.
  - The `live` and `mock` compose profiles, with mock GitHub and a bare git remote for `mock`.
  - `scripts/stack.sh`, `scripts/seed-sandbox.sh` and `scripts/check-ports.sh`.
  - The provider framework: `SFCT_TRACKER_BASE_URL` and `SFCT_CODEHOST_BASE_URL` read by the worker and the `api-*` workflows, `SFCT_MODEL_PLAN` and `SFCT_MODEL_IMPLEMENT` with `resolve_model`, the generic `SFCT_GIT_CLONE_URL`, `SFCT_GIT_USERNAME` and `SFCT_GIT_TOKEN` for the runner, and `docs/guides/adding-a-provider.md`.
  - The `ticket_busy` guard and the run-list cap.
- Acceptance outline:
  - On `live`, an issue labelled `agent:ready` shows on the Start page, and a run makes a real plan call to Ollama and opens a PR from the canned edit.
  - Labels follow the status table, comments update in place, and a retried activity makes no duplicates.
  - On `mock`, the same run passes in CI.
  - `scripts/check-ports.sh` passes on both profiles and takes the two base URLs as arguments, and the deployed backend is named by one env var.
- Depends on: the captain's sandbox repo and token (O1) for the `live` half.
  The `mock` half does not need them.
- Absorbs from old #3: the integration error contract with real GitHub failure mapping, and the timeout alignment.
- Absorbs from old #4: ticket-state visibility, the owner of the writeback question (now the tracker port, with comment and status), and the real MR and comment steps that slice 2 left as stubs.

### Slice 5: Real agent harness, live end to end

- Goal: the same run with a real model doing the edit, from the UI to a PR, on local inference.
- Scope outline:
  - The `claude_code` adapter, and `tool_loop` only if slice 3 says so.
  - Remove `int-llm-implement`, and tune the plan prompt and the model pull from the spike.
  - The `implement` activity with heartbeats and `TRY_CANCEL`, and the `cancel` action pulled forward from the guardrails slice, because a harness can run for many minutes.
    It is valid in every state a run has not ended in.
  - The Claude switch by env (`SFCT_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5`), `SFCT_HARNESS_TIMEOUT_S`, and preset sizes from the spike.
  - `scripts/check-live.sh`, and the live seeds adjusted to what the spike found passes.
- Acceptance outline:
  - The Success demo passes on `live` with the default model: a local model if the spike found one that clears the bar, else Haiku for the edit under O3(c) with the local model still doing the plan.
  - Cancel during implement ends the run within about 10 seconds and kills the harness process.
  - Switching to Haiku needs only env changes.
  - The spike's bar and the seeded issues that pass are recorded in this spec.
- Depends on: slices 3 and 4.
- Absorbs from old #3: the `cancel` action.
  Pause, resume and Extend stay in slice 7.
- Absorbs from old #4: the goal that tickets behave distinctly, as the live seed set.

This is the first point at which the PoC meets the revised goal.

### Slice 6: Clarifying questions

- Goal: the agent can stop and ask, and the user answers in the UI.
- Scope outline:
  - The `QUESTIONS` protocol in `int-llm-plan`, and the same path from `needs_input` job results.
  - `AWAITING_ANSWER`, the `questions` gate, and the `answer` action with its validator.
  - The prompt box and the "Use your best judgement" chip.
  - The mock scenario for `ambiguous`, and BUG-404 as the live demo.
- Acceptance outline:
  - A vague issue produces questions, and the run waits across a worker restart.
  - The answers produce a plan that reflects them.
  - The round cap forces a plan, and a model that ignores the protocol still produces a plan.
- Depends on: slice 4 for the `mock` path and slice 5 for the live demo.
  It can land before slice 5 on `mock` only.
- Absorbs from old #3 and #4: nothing.
  It turns old story A's vague-plan demo into a question demo.

### Slice 7: Guardrails

- Goal: a run is cheap, bounded and recoverable on local inference.
- Scope outline:
  - Worker-offline behaviour from Contract 4, with its banner.
  - Budgets recalibrated from the spike, the Budget exceeded gate, and Extend.
  - The inference gateway with ledger, run allowance, token window and concurrency cap, the provider table that routes by model prefix and holds the `anthropic` key, the upstream idle timeout, and the `LlmRateLimited` pause.
  - Move Ollama off `agent-net` and point the harness at the gateway, so no model call bypasses it.
  - Switch the plan call and the runner to the gateway's routing: `int-llm-plan` and the runner send the full `provider/model` string, and `ANTHROPIC_API_KEY` moves from the runner env to the gateway env, so a Claude `SFCT_MODEL_PLAN` becomes legal.
  - The run-start cap through visibility, `GET /rate` and `GET /runs/active`.
  - The retry overlay and retry log, pause and resume, and cancel tests in every state, including mid-retry and mid-harness.
  - The `api-dev-*` workflows, the Dev drawer, and the dev docs.
- Acceptance outline:
  - With the worker stopped, a start returns `503` and creates no run, and an existing run reads as degraded without hanging.
  - A large ticket on the 100k preset stops at Budget exceeded, and Extend continues without redoing the finished calls: an implement stop starts a new job from the pushed work in progress.
  - A 6th start within an hour gets `429`.
  - Two runs under a shared limit both pause, and Resume stays locked until the reset.
  - A failure that outlasts 5 attempts ends `FAILED`, and pause shows "Pausing" and then `PAUSED`.
  - The gateway ledger matches the run's reported spend, allowing for rows marked `estimated`.
- Depends on: slice 5, and the spike's stop-status result.
- Absorbs from old #3: its whole scope, minus what the Simplified list drops.
- Its open questions resolve as follows:
  - Mock LLM tuning becomes gateway limit tuning.
  - The timeout conflict is settled in slice 4.
  - Per-attempt retry history stays out.
  - The total budget stays as the sum of the phases.
  - The real integrations are built in slices 4 and 5.
  - The deferred review items go here (the wrapper's 403 body shape and payload validation) and to slice 4 (the list cap).

### Slice 8: Polish and demo script

- Goal: the PoC can be shown to a colleague without narration, in either profile.
- Scope outline:
  - The run list screen with a state filter.
  - The remaining `mock` scenarios, so each seeded ticket behaves distinctly.
  - Final badge icons and hex values for the ten badges in both themes, with the light-theme contrast fix and a system-dark check.
  - Banner wording (the banners themselves arrive with slice 7), the narrow layout, and plain wording in place of raw error codes.
  - The demo script: the live happy path, each exception story on `mock`, and the happy path again for each provider setup that has landed (slices 9 to 11).
  - The docs accuracy pass.
- Acceptance outline:
  - Any run can be found and reopened from the list, including one waiting at a gate.
  - Every badge is readable in both themes, and no raw error code is a primary message.
  - Someone other than the author follows the demo script cold.
- Depends on: slice 7.
- Status: built (issue #4), see "Observed results (slice 8)".
- Absorbs from old #4: all of its scope except what slices 4 and 5 took: ticket-state visibility and the real MR and comment steps (slice 4), and distinct ticket behaviour for the live seeds (slice 5).
  That includes the pinned Dockerfile base image (the image changes for the runner in slice 4, so pin it there if convenient), the `.claude/CLAUDE.md` correction, and the README and docs pass.

### Slice 9: Local file tracker and local code host

- Goal: the whole demo runs on the author's machine with no outside account: tickets from a json or yaml file, the MR as a record in a local bare repo, and Ollama.
- Scope outline:
  - `python/local_backend/` with the tracker routes and the code host routes, the `file-tracker` and `local-git` compose profiles, and `stack.sh` adding them from the backend values.
  - A sample `tickets.yaml` and `tickets.json` with the same seeds as the live ones (each `id` equal to the name of its patch under `canned-patches/`, so the `fake` harness finds it), and a seed step that creates the bare repo from `seeds/sandbox-package/`.
  - The local code host isolation: the runner mounts only `repo.git`, and the seed step sets its owner and installs the `pre-receive` hook.
  - The provider tests listed in Validation, and the runner test for the local repo.
- Acceptance outline:
  - With `SFCT_TRACKER_BACKEND=file` and `SFCT_CODEHOST_BACKEND=local`, a run from the UI ends with the status changed in the file, a comment in it, and an MR record whose branch holds the commit.
  - The same run passes with the json file and with the yaml file.
  - A ticket added to the file by hand while the stack runs appears on the Start page after a refresh.
  - The harness user cannot write `SFCT_LOCAL_GIT_DIR`, and a push to the base branch is rejected.
  - `scripts/check-ports.sh` passes against both backends.
- Depends on: slice 4.
  It needs no token.
- Absorbs from old #3 and #4: nothing.

### Slice 10: GitLab code host

- Goal: the MR goes to GitLab instead of GitHub by changing `SFCT_CODEHOST_BACKEND`.
- Scope outline:
  - `workflows/backends/gitlab/int-codehost-*.json` (the four operations), the GitLab failure mapping in `lib-integration-response`, and the `GitLab Token` credential in the deploy script.
  - `Mr.ci` from `head_pipeline`, shown in the Tracker and MR strip.
  - A mock GitLab in `mock_apis/gitlab.py` (merge request, notes, tree and raw file endpoints, failure injection), so CI runs the backend with no account.
  - The runner's `GIT_*` settings for a GitLab remote.
- Acceptance outline:
  - `scripts/check-ports.sh` passes against the mock GitLab in CI.
  - A mixed run (GitHub tracker, GitLab code host) opens one MR, updates its comment in place, and the strip shows its state and CI status.
  - A run on a real GitLab project passes when O9 provides one.
- Depends on: slice 4.
  The live half needs O9.
- Absorbs from old #3 and #4: nothing.

### Slice 11: JIRA tracker

- Goal: tickets come from JIRA through `acli`, by changing `SFCT_TRACKER_BACKEND`, and nothing goes back to it: JIRA is read-only for now, and a person moves the ticket.
- Scope outline:
  - A JIRA tracker backend that talks through `acli` and answers the four tracker operations.
    It replaces the n8n-folder JIRA backend and its Basic Auth credential.
  - Opt-in by a label (`aiatm-sandbox`): only labelled tickets are listed or readable.
  - Read-only, enforced in one place: an allowlist of the two `acli` read commands, with a test that every write is rejected.
    `tracker-comment` and `tracker-set-status` answer the read-only result, and the workflow records the write as skipped (see Ticket above).
  - The failure mapping covers `acli` errors.
  - The mock JIRA wired into the `mock` profile for CI, with a fake `acli` over it and the sandbox label on its live-sim tickets.
  - A patch under `canned-patches/` for each mock JIRA key that a mock run uses (keys such as `HOOK-102`), so the `fake` harness can make the edit.
- Acceptance outline:
  - `scripts/check-ports.sh` passes against the mock JIRA in CI, with its read-only branch.
  - A run with the JIRA tracker and the GitHub code host completes with the tracker writes recorded as skipped, and the mock JIRA is unchanged afterwards (`scripts/check-jira-tracker.sh`).
  - A run on a real JIRA workspace is the owner's step, with their `acli` login; the `acli --json` output shape is verified only then.
- Depends on: slice 4, which moves and renames the get and list workflows.
  The live half needs O9.
- Absorbs from old #3 and #4: nothing.

Slices 5 to 7 change the command order of a workflow that may have open runs.
Each gates that change with `workflow.patched` and ships a Temporal `Replayer` test of a saved history (see Migration).

Slices 3, 4 and 5 reach the working end-to-end PoC.
Slice 6 adds the clarifying state, slice 7 the guardrails, and slice 8 the polish.
Slices 6 and 7 are independent of each other and can swap.
Slices 9 to 11 add providers.
Each depends only on slice 4, so they can land in any order, before or after slices 5 to 8.

Rollback: stop the stacks and revert the compose and workflow changes.
Live data is on the sandbox repo, where closing the PRs and deleting the `agent/*` branches undoes a run.
The labels are harmless.
Slice 1's change to `stacks/n8n/compose.yaml` and `stacks/temporal/compose.yaml` still reverts as before, then `docker compose -f stacks/ticket-agent/compose.yaml down -v` and `docker network rm ai-atm`.

Migration: slice 4 changes `RunInput` (`ticket_key` becomes `ticket_id`), `RunView` and the activity set, so runs started before it cannot replay.
There is no migration.
Terminate old runs or reset Temporal (`docker compose -f stacks/temporal/compose.yaml down -v`) when slice 4 lands.
The mock data is disposable.
From slice 5 on, a change that alters the command order of a workflow with open runs must use `workflow.patched`, and a saved history is replayed in a test.
Rolling code back while runs started on the newer code are open means terminating those runs, because the older code cannot replay them.
A replay failure (`NondeterminismError`) leaves the run unreadable, so it shows as `UNKNOWN` and counts as worker offline, which also blocks the busy check and `GET /runs/active`.

## Open Decisions

Each has options and a recommendation.
O1 is the captain's to settle, and so is O9 when slices 10 and 11 reach live testing.
The others default to their recommendation unless the captain overrides it, and O3 to O6 are closed by the spike.
O8 can wait until a board view is built.

### O1. Sandbox repo and token (the captain)

Options:

- (a) a new private repo under `AndoNorth`, for example `AndoNorth/ai-atm-sandbox`, with a fine-grained token limited to it.
- (b) a public repo.
- (c) a GitHub App instead of a token.

Recommendation: (a).
A private repo keeps issue text trusted, which the agent security notes assume.
A fine-grained token scoped to one repo limits the damage of a leak.
A GitHub App is cleaner for later and is more setup than a PoC needs.
Needed from the captain: the repo name, the token (delivered through the gitignored env file, never committed), and creating the repo.
The seed script creates the labels and issues once the token exists.
Also wanted, only for the spike's Haiku baseline (proof 8) and the Haiku switch: an Anthropic API key with a spend cap.
This spec creates none of these.

### O2. Where Ollama runs

Options:

- (a) a containerised `ollama` service in the `live` profile with a model volume and a one-shot pull.
- (b) the host Ollama through `ollama-relay`, as slice 2 does today.

Recommendation: (a) as the default, because the goal says everything deploys with compose, with (b) kept as the `host-ollama` profile.
The caveat is that the host already holds large pulled models, so (a) downloads them again, and GPU passthrough into a container needs the NVIDIA container toolkit.
The captain may prefer (b) for the PoC.

### O3. Default harness and model value (after the spike)

The harness and the model are configuration (`SFCT_HARNESS`, `SFCT_MODEL_IMPLEMENT`), so this decision only sets the default value in `live.env`, and every option stays selectable afterwards.

Options:

- (a) Claude Code through Ollama's Anthropic endpoint.
- (b) our own `tool_loop`.
- (c) Haiku by default with local for plan only.

Recommendation: start with (a), because it also gives the Haiku path with a base-URL change.
Fall back to (b) if the spike shows the Claude Code prompt overwhelms the candidate models.
Choose (c) only if no local model clears the bar.
The model name is decided from the spike's table.

Decided by the spike: (a), `SFCT_HARNESS=claude_code` with `SFCT_MODEL_IMPLEMENT=ollama/gemma4:latest` at a 32768 context.
See "Observed results (spike)".

### O4. How the plan step sees the repo

Options:

- (a) a chat completion with a repo digest (tree, README, files named in the issue) from `codehost-get-digest`.
- (b) the plan step also runs through the harness in a read-only mode.

Recommendation: (a).
It is cheap, model-agnostic and needs no workspace.
Move to (b) only if the spike shows plans from a digest are too vague on the sandbox repo.

Decided by the spike: (a).
See "Observed results (spike)", proof 9.

### O5. Preset sizes

The 25k, 50k and 100k presets and their 20 to 80 split were sized for the mock.
A multi-turn harness may spend several times that on input tokens alone.
Options:

- (a) keep the names and rescale the numbers from the spike.
- (b) change the unit, for example turns or minutes.
- (c) keep both.

Recommendation: (a), set after the spike, with the split revisited.

Decided by the spike: (a), rescaled to 100k, 200k and 400k with a 10 and 90 split.
See "Observed results (spike)", and "Observed results (slice 5)" for what the live runs used.

### O6. A harness job that fails

Options:

- (a) fail the run at once with a plain message.
- (b) retry the job once automatically on `no_changes`.

Recommendation: (a) for the first cut.
It is predictable and the user starts a new run.
Revisit with the spike's pass rate.

### O7. Sandbox repo contents

Options:

- (a) a small Python package with pytest.
- (b) a small JavaScript project.

Recommendation: (a).
The runner image is Python and can run the tests without more tooling.

### O8. Board vocabulary for the tracker

Options:

- (a) Keep `TicketStatus` at six values and treat the intake columns as plain labels read through `Ticket.labels`.
- (b) Add the intake columns to `TicketStatus`, so the board is a first-class view in every backend.
- (c) A separate board contract next to the ticket one.

Recommendation: (a) until a board view is built.
It changes no contract, and the mapping of stage to label already lets a repo rename a column.
Move to (b) when a second backend needs the same columns, because JIRA would map them to workflow states.

### O9. GitLab and JIRA targets for live testing (the captain)

The mocks cover CI, so this matters only for the live half of slices 10 and 11.

GitLab options:

- (a) a private project on gitlab.com with a project access token (`api` and `write_repository`).
- (b) a project on an existing self-hosted GitLab.
- (c) a GitLab container in compose.

JIRA options:

- (a) a free Jira Cloud site with a sandbox project.
- (b) a sandbox project on an existing site.

Recommendation: for GitLab, (a) or (b), whichever lets the captain create a throwaway project, and not (c), because a GitLab container needs several GB of memory and minutes to start for a PoC that already has a mock.
For JIRA, (b) if a sandbox project exists, else (a).
Needed from the captain: the GitLab URL, project and token, and the JIRA site and a base JQL, plus the opt-in label to put on the sandbox tickets (`acli` is already logged in, so no token).
They arrive through the gitignored env file and are never committed.
This spec creates none of them.

### O10. How Claude Code authenticates

Options:

- (a) an Anthropic API key only (`ANTHROPIC_API_KEY`), held by the inference gateway.
- (b) also allow a subscription token (`CLAUDE_CODE_OAUTH_TOKEN`, made with `claude setup-token`) passed to the Claude Code process.

Recommendation: (a).
With a key, every call goes through the gateway, so it is counted, limited and cancellable, and the agent never holds the real credential.
A subscription token has to be in the environment of the Claude Code process, so the agent would hold a real credential, which breaks the rule that the harness never does, and its limits belong to the subscription and not to the gateway's allowance.
Allow (b) only as a local, single-user opt-in if the captain accepts that, and after checking the current terms for automated use of a subscription.

Decided in slice 5: (a), as a guard and not a convention (see "Subscription guard").

### Carried over from the original spec

- Per-attempt retry history is unavailable from Temporal.
  Still out.
  If wanted, the worker would have to record attempts itself.
- The total budget equals the sum of the phase allowances, so the total check is redundant.
  Kept as designed.
- Final status hex values and badge icons were finalised in slice 8 (`docs/system-design/ui-theme.md`, "Status badges").
- `SFCT_MIN_LLM_TOKENS` (500) and the gateway limit defaults are guesses to tune in slice 7.

Closed since the original: `$env` access in n8n nodes, the shared network name, and workflow updates on the dev server.

## Out of Scope

- Rerun-with-same-inputs controls.
  Restart from the failed step is in scope (see Agent process).
- Push updates (SSE or WebSocket).
- Merging the PR, and an agent that picks up `agent:ready` issues by itself.
- More built-in providers than the Providers section lists.
  The extension points are the preparation.
- A cost cap separate from tokens.
- Multiple users, auth, and per-user rate caps.
- Sending a message to a running agent.
- SPA production hosting, TLS, and deployment outside the local compose stacks.
- More than one repo per deployment.
- Guaranteeing that a small local model writes a correct change.
- A triage or explore agent, and a board view over every status.
  The board vocabulary only prepares for them.

## Replan notes

What changed from the original spec:

- The goal moved from "everything inside the system is real, outer APIs mocked" to "a working end-to-end run on real inference with a real PR".
  The outer systems are now real in the `live` profile and mocked only in `mock`.
- GitHub issues and labels replace JIRA, and GitHub pull requests replace GitLab, for the first working PoC.
  JIRA and GitLab then return as providers behind the same ports (slices 10 and 11), alongside a local file tracker and a local code host (slice 9), because the model, tracker and code host are now chosen by configuration.
- Ports for the tracker and the code host are new, with neutral shapes and neutral webhook names.
- A providers framework is new: four swappable kinds (tracker, code host, harness, model), each with an interface, built-ins, an extension point and a written bar, after Sandcastle's agent and sandbox providers and falanx's `provider/model` string.
- The implement step changed from one chat completion to a harness job on a new agent runner service.
- Human-in-the-loop gained a clarifying-questions state.
- Guardrails changed to our own counters, enforced by a gateway, because there are no provider rate-limit headers and a harness makes many calls per step.

What is superseded:

- The non-goal "no real JIRA, GitLab or LLM calls, and real code generation", and the Problem framing that went with it.
- Mock JIRA as the ticket source, the planned mock GitLab as the only MR target (a mock GitLab returns in slice 10 as test support), `ticket_key` as the lookup id (it stays as the display string), `jira-get-issue` and `jira-search` as webhook names, and the planned `jira-comment` and `gitlab-create-mr`.
- `int-llm-implement`, replaced by the runner.
- `llm_implement` returning a `diff`, and the stubbed `open_mr` and `comment_ticket`.
- `RateLimiterWorkflow`, `report_llm_limit`, provider rate-limit header pass-through, `LLM_MIN_TOKENS_LEFT`, and the mock LLM token window with 429 and headers.
- `cancellation_type=ABANDON` for the implement step.
- The mock LLM `pass` mode and the sim-profile LLM mock that was never built.
- The Dev drawer's failure targets `gitlab` and `jira`, now `tracker` and `codehost`, and mock-only.
- The old slice list (slices 3 and 4 as written), replaced by slices 3 to 11 above.
  Issues #3 and #4 need rewriting to match.
- The preset numbers, pending the spike.

Stories in `docs/system-design/ui-user-story.md` that need rewording (not edited in this task):

- The header paragraph that names this spec as the winner on conflict is still right and needs no change.
  The source mockup note stays.
- "Who and why": "when a ticket lands" is fine.
  Add that the agent now produces a real PR.
- Decision Q1 and the presets line: the numbers change after the spike.
- Happy path HOOK-102: step 1 (seeded tickets grouped by HOOK, BILL, AUTH, BUG) becomes the tickets labelled `agent:ready` on the sandbox repo.
  Step 7 (Open MR completes) and step 9 (Comment on ticket) now mean a real PR and a real issue comment and label.
  Add a step showing the Tracker and MR strip in sync.
  Step 6's "running cost" is 0 for local models.
- Story A (plan rejected, BUG-404 vague): BUG-404 now drives the new clarifying-questions story.
  Story A needs a different example ticket.
- Story B (budget exceeded, BILL-201 or AUTH-301): the large tickets are mock-only.
  On `live`, the trigger is a smaller preset or a chatty model.
- Story C (HOOK-103, GitLab 500 on the first MR attempt): HOOK-103 and the GitLab 500 are mock only.
  On `live` the example is a GitHub secondary-limit wait.
  A GitLab 500 works again on the mock GitLab once slice 10 lands.
  "JIRA 503" becomes a tracker 503.
- Story D (non-retryable failure): "bad ticket key, auth rejected" becomes a GitHub 404 or a rejected token.
- Story G (rate cap): unchanged in behaviour.
  The count now comes from Temporal visibility.
- Story I (MR asks for changes): "the same MR gets a new commit" now means a real commit on the real PR branch.
- Story J (LLM rate limit): "the LLM provider says too many requests" becomes the gateway's own window or concurrency limit.
  The pause, countdown and locked Resume stay.
- New stories to add: L, clarifying questions (the agent asks, the user answers in a prompt box), and M, the run state and the tracker or PR state disagree (the strip shows both).
- Run states and actions table: add an `AWAITING_ANSWER` row.
  In the Completed row, "MR and comment links" are the PR and issue links.
  The "Awaiting plan approval" badge text becomes "Waiting for you", because three states share it.
- "Where the original design session differs from the spec": add the JIRA, GitLab and mock changes.

Also in `docs/system-design/ui-theme.md` (listed for completeness): the Start screen columns (size is not a GitHub field, so show labels), the Dev drawer failure toggles (GitHub targets, mock only), and the "Waiting for approval" badge label.

Also stale elsewhere: `AGENTS.md` and `.claude/CLAUDE.md` describe a JIRA to opencode to GitLab flow.
They were corrected in slice 8.

## References

- Existing Temporal example: `python/worker.py`, `python/start_workflow.py`, `stacks/temporal/compose.yaml`.
- Built after slice 2: `python/ticket_agent/` (workflow, activities, service, wrapper), `python/mock_apis/` (`llm.py`, `jira.py`, `seed.py`), `python/n8n_integration/`, `stacks/ticket-agent/compose.yaml`, `workflows/`, `web/src/`, `scripts/check-ticket-agent.sh`, `scripts/deploy-workflows.sh`.
- n8n stack: `stacks/n8n/compose.yaml`; repo conventions: `.claude/CLAUDE.md`, `.claude/rules/git-conventions.md`; setup: `docs/guides/dev-env-setup.md`.
- UI user story (locked decisions, rewording listed above): `docs/system-design/ui-user-story.md`.
- UI theme, tokens and layout (locked decisions): `docs/system-design/ui-theme.md`.
- Issues: #2 (human gates, merged), #3 (guardrails, to be rewritten), #4 (polish, to be rewritten).
- Ollama Anthropic compatibility (usage fields, unsupported request fields, Claude Code setup): https://docs.ollama.com/api/anthropic-compatibility
- falanx, the author's Rust agent project (`~/workspace/automations/falanx`): the `provider/model` setting (`FALANX_MODEL`, `is_keyless_local`), `docs/OLLAMA.md` (measured local-model limits) and `docs/SANDCASTLE.md`.
- Sandcastle (https://github.com/mattpocock/sandcastle): the `AgentProvider` and `SandboxProvider` interfaces, and `docs/agents/adding-an-agent-provider.md` for the bar a built-in provider clears.
- GitHub REST API rate limits and secondary limits: https://docs.github.com/en/rest/using-the-rest-api/rate-limits-for-the-rest-api and https://docs.github.com/en/rest/using-the-rest-api/troubleshooting-the-rest-api
- Original design-session mockups (untracked scratch in the main checkout): `.lavish/ui-user-story.html`, `.lavish/ui-theme-layout.html`.
