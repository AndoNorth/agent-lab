# Adding a provider

Four things are swappable in the ticket-to-MR agent, and each is chosen by one configuration value, not by code.
This page is the bar a provider has to clear before it becomes a built-in, and the extension point for one that does not.
The design is in [the ticket-to-MR spec](../superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md), section Providers.

| Provider kind | Setting | Built in today | Extension point |
|---|---|---|---|
| Tracker | `AIATM_TRACKER_BACKEND` | `github`, `file` (a json or yaml file, no account), `jira` (read-only, through `acli`, opt-in by label) | Any HTTP service that implements the tracker operations, named by `AIATM_TRACKER_BASE_URL` |
| Code host | `AIATM_CODEHOST_BACKEND` | `github`, `gitlab`, `local` (a bare repo, no account) | Any HTTP service that implements the code host operations, named by `AIATM_CODEHOST_BASE_URL` |
| Agent harness | `AIATM_HARNESS` (the default) | `fake`, `claude_code` (`local` is planned, not built yet) | A Python class that implements the adapter contract, named as `AIATM_HARNESS=module:factory` |
| Model | `AIATM_MODEL_PLAN`, `AIATM_MODEL_IMPLEMENT`, each `provider/model` | `ollama/<tag>`, `mock/<name>` | A row in the provider table of `python/providers/model.py` |

The web app, wrapper, Temporal workflow and activities never learn which provider is in use.
Nothing provider specific crosses the contracts below.
The tracker, code host and model are read at deploy time from the compose env, so a swap is an env change and a restart.
The harness and model are also picked per run, from a short list the deployment configures.
The four kinds are independent, so any combination works.

## Tracker and code host

A tracker and a code host are each a set of n8n webhooks under `/webhook/int/`, called by the worker with the `X-Integration-Key` header.
The webhook names are neutral (`tracker-*`, `codehost-*`), and a backend is a folder of workflows that implements them:

```
workflows/backends/<backend>/int-tracker-get-issue.json
workflows/backends/<backend>/int-tracker-list-issues.json
workflows/backends/<backend>/int-tracker-comment.json
workflows/backends/<backend>/int-tracker-set-status.json
workflows/backends/<backend>/int-codehost-get-digest.json
workflows/backends/<backend>/int-codehost-open-mr.json
workflows/backends/<backend>/int-codehost-get-mr.json
workflows/backends/<backend>/int-codehost-comment-mr.json
```

`./scripts/deploy-workflows.sh` deploys the folder named by `AIATM_TRACKER_BACKEND` (the `int-tracker-*` files) and the one named by `AIATM_CODEHOST_BACKEND` (the `int-codehost-*` files), and deletes every other `int-*` workflow, so a switch leaves no stale webhook behind.
A backend that is not an n8n folder runs as a service instead: set `AIATM_TRACKER_BASE_URL` or `AIATM_CODEHOST_BASE_URL` to its URL, and it answers the same operations.
Credentials that a backend needs are `__CRED_*__` placeholders in its JSON, resolved by the deploy script (see how `__CRED_GITHUB_TOKEN__` is written from `GITHUB_TOKEN`, which `export_git_tool_token` fills from `AIATM_GIT_TOKEN`; a new code host adds its case there).

`gitlab` is the second n8n folder: it goes through `lib-gitlab-request` the way `github` goes through `lib-github-request`, maps GitLab's failures in `lib-integration-response`, and has its own fake in `python/mock_apis/gitlab.py` with `check-gitlab.sh` for what the neutral contract does not cover.
A code host that reports CI returns it as `ci` on the Mr (`passing`, `failing` or `pending`, left out when there is no pipeline), which `check-ports.sh` checks for shape.
GitLab's `head_pipeline.status` becomes `ci` in the `Shape` code of `int-codehost-get-mr`.
When there is a pipeline, a second call (`Call GitLab 2`) reads `/pipelines/<id>/jobs` and `Step 3` maps each job that is not skipped or manual to a check, with a failing job's `failure_reason` as its `summary`.
The GitHub folder reads the pull request's head commit check runs in a second call (`Call GitHub 2`) and maps them in `Step 3`: `checks` is one `{name, state}` per run (a failing run also carries `summary`, its output summary cut to 500 characters, which Watch CI puts in the fix feedback), `ci` is `failing` when any run failed, else `pending` when any has not completed, else `passing`, and `pipeline_url` is the first failing run's page, or the first run's.

`file` and `local` are the built-in example of that service shape: `python/local_backend/` answers the same eight operations, so `stack.sh` sets `AIATM_TRACKER_BASE_URL` or `AIATM_CODEHOST_BASE_URL` to it and `deploy-workflows.sh` deploys nothing for that port.
It is also the shortest model to copy for another backend that is not an n8n folder: [the local backends](#the-local-backends-file-and-local) below.

### The operations

| Operation | Input | Answer |
|---|---|---|
| `tracker-get-issue` | `ticket_id` | a Ticket: `id`, `key`, `title`, `body`, `url`, `status`, `labels`, `acceptance_criteria`, and `read_only: true` on a tracker the agent never writes to |
| `tracker-list-issues` | `status`, `limit` | TicketSummary rows: the same fields without `body` |
| `tracker-comment` | `ticket_id`, `body`, `marker` | `comment_id`. A second call with the same `marker` updates that comment in place. A read-only tracker answers the read-only result instead. |
| `tracker-set-status` | `ticket_id`, `status` | the status. It converges: the ticket ends with exactly one `agent:*`-style status, whatever it had. A read-only tracker answers the read-only result instead. |
| `codehost-get-digest` | `hint_paths` | `default_branch`, `files`, `readme`, `snippets`: the repo digest the plan call reads |
| `codehost-open-mr` | `ticket_id`, `branch`, `title`, `body` | an Mr: `id`, `url`, `branch`, `base`, `title`, `state`, `head_sha`. The same branch twice returns the one MR. |
| `codehost-get-mr` | `mr_id` | the Mr. `ci` is `passing`, `failing` or `pending` and is left out when there is no CI. `checks` lists `{name, state}` per check. `pipeline_url` links to the pipeline or failing check and is left out with `ci`. |
| `codehost-comment-mr` | `mr_id`, `body`, `marker` | `comment_id`, updated in place on a repeated `marker` |

The status values are `ready`, `running`, `needs-input`, `in-review`, `done` and `failed`.
An unknown status is a non-retryable 400.
The ids are strings, and the backend decides what they hold (a GitHub issue number, a JIRA key).
Writes must be idempotent, because Temporal retries an activity after a timeout and the retry must not duplicate a comment or a pull request.

### A read-only tracker

A tracker may be read-only, like `jira`: a person moves the ticket and the agent never writes to it.
It answers `tracker-comment` and `tracker-set-status` with HTTP 200 and `{"read_only": true, "applied": false, "message": "..."}`, and marks its tickets `read_only: true`.
That is a defined answer, not a failure: it is not retried, and the workflow records the write as skipped (the Comment step is `skipped`, `skipped` on the run lists each write, and the run page and the Tracker and MR strip say read-only).
`check-ports.sh` reads `read_only` from `tracker-get-issue` and asserts that shape instead of the write contract, and that the ticket is unchanged afterwards.
It is the one place a service that is not an n8n folder holds the rule, so `python/jira_tracker/acli.py` is an allowlist of the two `acli` read commands and the tests prove every write is refused before a process starts.

### The error contract

A failure answers with the HTTP status and one body shape:

```json
{"error": {"status": 429, "retryable": true, "retry_after_s": 30, "message": "rate limited"}}
```

- `retryable` is true for 5xx and for rate limits, false for the rest (a 404 on an unknown ticket, a 400 on bad input, a 401 or 403 on a bad credential).
- A rate limit maps to a retryable 429 with `retry_after_s` greater than zero.
  GitHub signals one with a 429, or with a 403 that carries `x-ratelimit-remaining: 0` or a rate limit message.
- An upstream timeout is shorter than the activity timeout, so the backend answers with its own error before Temporal gives up.
- A message never contains a credential.

`workflows/lib-integration-response.json` maps an HTTP node's result to this shape, so a backend built from the same pattern as the GitHub one gets the contract by reusing it.

### The bar

A tracker or code host becomes a built-in when it:

1. passes `./scripts/check-ports.sh <tracker-url> <codehost-url> --ticket <id>` against a real sandbox, with `--branch <existing branch>` so the pull request operations run too;
2. passes the rate-limit assertions where failures can be injected (`--mock-admin`, which today means the mock service);
3. maps its failures to the error contract above;
4. takes its configuration from env only, with the names listed in a committed `.env.example`;
5. writes only to the one sandbox repo or project it is configured for.

A service that is not an n8n folder, like `local-backend`, clears the same bar against its own URL: `./scripts/check-ports.sh http://localhost:8300 http://localhost:8300 --ticket HOOK-102 --branch <branch in the repo>`, with the rate-limit assertions skipped.

`check-ports.sh` speaks only the neutral operations, so it is the same command for every backend.
It relabels the ticket it is given and puts it back as it found it.

### The JIRA tracker (`jira`)

`python/jira_tracker/` is the same service shape as `local_backend`: it reuses its app and answers the tracker operations at `http://jira-tracker:8300`.
It reads through `acli jira workitem view` and `acli jira workitem search` and nothing else, only for tickets that carry the `aiatm-sandbox` label, scoped further by `AIATM_JIRA_BASE_JQL`.
The setup, the mount of the owner's `acli` login and the settings are in [the JIRA tracker](../dev-env-setup.md#the-jira-tracker-acli).
An `acli` login carries write scopes, so read-only rests on that allowlist and not on JIRA, and a dedicated Browse-only account is the recommended login once the organisation approves `acli` ([details](../dev-env-setup.md#the-jira-tracker-acli)).
To point it at another JIRA workspace, with other project keys, teams and workflow states, follow [applying the JIRA backend to your own workspace](../dev-env-setup.md#applying-the-jira-backend-to-your-own-workspace).
In the mock profile `python/jira_tracker/bin/fake-acli` answers the same two commands from the mock JIRA, so the service and the allowlist run unchanged.

### The local backends (`file` and `local`)

`python/local_backend/` is one small FastAPI service with two groups of routes, `POST /<operation>` with `X-Integration-Key`, answering the contract above and its error shape.
`AIATM_TRACKER_BACKEND=file` turns on the tracker group, `AIATM_CODEHOST_BACKEND=local` the code host group, and a group that is not selected has no routes.
`stack.sh` adds the `file-tracker` and `local-git` compose profiles from those two values and points the base URLs at `http://local-backend:8300`.
Nothing else changes: the workflows, the worker and the web app run as they do for GitHub.

The tracker reads `AIATM_TRACKER_FILE`, and the extension picks the format.
The sample files are `seeds/file-tracker/tickets.yaml` and `tickets.json`, one item for each live seed, with the `id` equal to the name of its canned patch.

```yaml
tickets:
  - id: HOOK-102              # required, [A-Za-z0-9._-]{1,64}, unique
    key: HOOK-102             # display string, defaults to id
    title: Sign webhook payloads with HMAC-SHA256
    body: Markdown body.
    status: ready             # ready | running | needs-input | in-review | done | failed, absent means none
    type: Story               # type, priority and project are optional
    labels: ["sim:small"]
    acceptance_criteria: ["Header is the hex HMAC-SHA256 of the raw body"]
    comments: []              # written by the agent: {id, body, marker, at}
```

- The file is read on every request, so a hand edit shows on the next one, and a status or comment write replaces the file by an atomic rename under a lock.
  A person saving in the same instant can lose one of the two edits, so run one instance.
- A yaml file keeps its comments when the service rewrites it.
- An item with a missing or repeated `id`, an unknown `status` or no `title` fails every operation with a non-retryable 422 that names the item.
- `Ticket.url` is null, and only items whose `status` is `ready` are listed as ready.

The code host keeps `AIATM_LOCAL_GIT_DIR` with `repo.git` (the bare repo the runner clones and pushes to) and `mrs/` (one JSON file per MR, `id` is the branch with `/` replaced by `-`).

- `codehost-open-mr` returns the record for the branch when there is one, so the same branch twice is one MR, and it refuses a branch that is not in the repo.
- `codehost-get-mr` reads the head from the branch ref and reports `merged` when the branch tip is an ancestor of the base and has moved since the MR opened.
  `url` is null, so a person reviews with `git diff` in the repo.
- A person merges by working in the bare repo directly, as the repo's owner, because the hook only stops pushes:
  `docker exec -u 10001 ticket-agent-local-backend-1 git -c safe.directory='*' -C /local-git/repo.git update-ref refs/heads/main refs/heads/agent/<branch>` fast-forwards main, and the MR then reads `merged`.
- Isolation, because a path remote has no token and no branch protection: the runner mounts the `repo.git` volume and not `mrs/`, the seed step (`python -m local_backend.seed`, the one-shot `local-git-init` service) gives `repo.git` to the runner's user (10001) with no group or other write bit, and installs a `pre-receive` hook that rejects a push to the base branch.
  A harness process running as any other user cannot write the repo, and the runner itself cannot move the base branch.
  The real harness runs as its own user (uid 10002), so it cannot write the repo.

The service runs as the host user (`AIATM_LOCAL_UID`) so the ticket file a person edits stays theirs after a rewrite, and its directory is bind-mounted whole because a rewrite renames over the file.

## Agent harness

The harness edits the workspace and says what happened.
It never touches git or the network: the runner clones, branches, commits and pushes, and it gives the harness an environment with no git token and no integration key.

```python
class Harness(Protocol):
    async def run(self, inp: AdapterInput) -> AdapterOutput: ...
```

`AdapterInput` carries the workspace path, the task (ticket, approved plan, optional reviewer feedback), the limits (`max_tokens`, `timeout_s`), the model, the model base URL, a progress callback, the restricted environment, a `trace` callback and the unprivileged `run_as` user.
`AdapterOutput` carries the outcome (done, needs input, failed or interrupted), a summary, token usage, the number of model turns and a log tail.
`python/agent_runner/harness/__init__.py` has the definitions, and `fake.py` is the reference: it applies a canned patch from `seeds/canned-patches/`, so a run needs no model.
`claude_code.py` is the real one.

An adapter also reports what the agent did, in the neutral trace the run page shows.
For each tool the model calls it calls `inp.trace(TraceEntry(kind="tool_call", tool=..., category=..., summary=..., args=...))`, and for each answer `TraceEntry(kind="tool_result", ..., result=..., ok=..., ref=<seq of the call>)`.
The runner numbers, truncates and redacts the entries, so an adapter only maps its own events.
`category` is one of `read`, `edit`, `write`, `bash`, `search` or `other`, and `summary` is one short line such as `Edit src/acme/billing.py`.
A harness that spawns a process starts it in its own process group and kills the group on cancel or timeout, with `inp.run_as` as its user when that is set.

The runner refuses to start a job while the environment holds a Claude subscription token, or a real Anthropic key next to a non-Anthropic `AIATM_MODEL_IMPLEMENT` (`python/agent_runner/guard.py`).
A new adapter does not change that, and it must not read credentials from anywhere but `inp.env`.

To use a harness of your own, set `AIATM_HARNESS=module:factory` for the runner, where `factory()` takes no arguments and returns an object with that `run` method.
A harness becomes a built-in when it:

1. has a non-interactive run mode and takes its prompt through stdin or a file;
2. has a tool allow-list, so it never waits on a permission prompt;
3. authenticates through the environment it is given;
4. returns a machine readable result with token usage;
5. passes the same adapter contract tests as `fake` (`python/tests/runner/test_harness.py`), and maps its events onto the trace (`python/tests/runner/test_claude_code.py` shows how to test that against a fake binary).

The harnesses have three names:

| Name | What it is |
|---|---|
| `fake` | Canned patches, no model. |
| `local` | Planned, not built yet. Claude Code wrapped around a local Ollama model. Today `claude_code` is the only built-in name, and it covers the Ollama path. |
| `claude_code` | Claude Code on Claude through an API key, never a subscription. |

`local` and `claude_code` will share one adapter (Claude Code 2.1.301, pinned in the runner image), and the name will pick the model path.
`claude_code` takes a hosted Claude model by env only: `AIATM_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5` and `ANTHROPIC_API_KEY`.
`tool_loop` stays a reserved name, not built, because Claude Code drives the default local model.

## Model

A model is one string, `provider/model`, such as `ollama/gemma4:e2b`.
`AIATM_MODEL_PLAN` is used by the plan call and `AIATM_MODEL_IMPLEMENT` by the harness, so the two phases can use different providers.
`python/providers/model.py` has `resolve_model`, which parses the string into the provider, the bare model id, the upstream URL and the key variable, and `require_model_keys`, which stops the worker at startup with a message naming the missing variable instead of failing mid-run.
Neither phase calls a model directly: `int-llm-plan` and the harness runner send the full `provider/model` string to the inference gateway, which resolves it with the same `resolve_model`, forwards the call, counts the tokens and enforces the budget and the shared rate limit.
So a new provider row needs no change in n8n or the runner, and the model keys live only on the gateway (see [Guardrails and the Dev drawer](../dev-env-setup.md#guardrails-and-the-dev-drawer)).

A model becomes a built-in when it speaks the Anthropic Messages shape (or is wrapped to), reports token usage, and stops generating when the connection closes.
Ollama serves that shape at `/v1/messages`.
Keys and hosts live in the gitignored `.env`, never in a compose file.

## A candidate that fails the bar

It is not forbidden.
It runs through the extension point, outside the built-in set.
