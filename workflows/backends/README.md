# Tracker and code host backends

A tracker and a code host are ports: the worker, the workflow and the web app know a fixed set of operations, and a backend is whatever answers them.
Each is chosen by one setting, so a swap is an env change and a restart, and nothing provider specific crosses the contract.

| Port | Setting | Backends | Where each lives |
| ---- | ------- | -------- | ---------------- |
| Tracker | `SFCT_TRACKER_BACKEND` | `github` | an n8n folder here, `workflows/backends/github/` |
| | | `file` (a json or yaml file, no account) | the service in [python/local_backend/](../../python/local_backend/README.md) |
| | | `jira` (read-only, through `acli`) | the service in [python/jira_tracker/](../../python/jira_tracker/README.md) |
| Code host | `SFCT_CODEHOST_BACKEND` | `github`, `gitlab` | n8n folders here |
| | | `local` (a bare repo, no account) | the service in [python/local_backend/](../../python/local_backend/README.md) |

The two ports are independent, so any combination works.
For another kind of provider (harness, model) see [docs/guides/adding-a-provider.md](../../docs/guides/adding-a-provider.md).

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

`./scripts/deploy-workflows.sh` deploys the folder named by `SFCT_TRACKER_BACKEND` (the `int-tracker-*` files) and the one named by `SFCT_CODEHOST_BACKEND` (the `int-codehost-*` files), and deletes every other `int-*` workflow, so a switch leaves no stale webhook behind.
A backend that is not an n8n folder runs as a service instead: set `SFCT_TRACKER_BASE_URL` or `SFCT_CODEHOST_BASE_URL` to its URL, and it answers the same operations.
Credentials that a backend needs are `__CRED_*__` placeholders in its JSON, resolved by the deploy script (see how `__CRED_GITHUB_TOKEN__` is written from `GITHUB_TOKEN`, which `export_git_tool_token` fills from `SFCT_GIT_TOKEN`; a new code host adds its case there).

The issue body is the agent's prompt, so the GitHub tracker sets `start_refusal` on an issue whose `author_association` is not `OWNER`, `MEMBER` or `COLLABORATOR` (and on one that carries none).
The Start page shows the reason and does not offer the ticket, the wrapper refuses its start with a 403 `ticket_refused` carrying it, and the run's first step fails a ticket that reached it anyway.
Comments are not read, so they are not checked. `check-ports.sh --mock-admin` makes issues by each author kind on the mock GitHub (`POST /_admin/github/issue`) and asserts it.

`gitlab` is the second n8n folder: it goes through `lib-gitlab-request` the way `github` goes through `lib-github-request`, maps GitLab's failures in `lib-integration-response`, and has its own fake in `python/mock_apis/gitlab.py` with `check-gitlab.sh` for what the neutral contract does not cover.
A code host that reports CI returns it as `ci` on the Mr (`passing`, `failing` or `pending`, left out when there is no pipeline), which `check-ports.sh` checks for shape.
GitLab's `head_pipeline.status` becomes `ci` in the `Shape` code of `int-codehost-get-mr`.
When there is a pipeline, a second call (`Call GitLab 2`) reads `/pipelines/<id>/jobs` and `Step 3` maps each job that is not skipped or manual to a check, with a failing job's `failure_reason` as its `summary`.
The GitHub folder reads the pull request's head commit check runs in a second call (`Call GitHub 2`) and maps them in `Step 3`: `checks` is one `{name, state}` per check name, from the newest run of that name (the highest id, since each workflow run files its own check runs and a pull request title edit adds a second `PR title` run to the same commit), and a failing run also carries `summary`, its output summary cut to 500 characters, which Watch CI puts in the fix feedback. `ci` is `failing` when any of those runs failed, else `pending` when any has not completed, else `passing`, and `pipeline_url` is the first failing run's page, or the first run's.
When that read is refused with a 403, as a fine-grained token's is on a private repo (it has no Checks permission; a public repo's check runs are served to any token), `Step 3` asks instead for `/actions/runs?head_sha=<head>`, `Step 4` reads `/actions/runs/<id>/jobs` for each run and `Step 5` maps the jobs the same way: a job is a check under its name (the name GitHub files its check run under), a skipped job is left out, the newest run answers for a name that several runs share, a run with no job yet stands for itself, and a failing job's `summary` is `Failed step: <names>`.
A token with neither read gets the Mr without `ci` and `checks`.

`file` and `local` are the built-in example of that service shape: `python/local_backend/` answers the same eight operations, so `stack.sh` sets `SFCT_TRACKER_BASE_URL` or `SFCT_CODEHOST_BASE_URL` to it and `deploy-workflows.sh` deploys nothing for that port.
It is also the shortest model to copy for another backend that is not an n8n folder: [the local backends](#the-local-backends-file-and-local) below.

## The operations

| Operation | Input | Answer |
|---|---|---|
| `tracker-get-issue` | `ticket_id` | a Ticket: `id`, `key`, `title`, `body`, `url`, `status`, `labels`, `acceptance_criteria`, `read_only: true` on a tracker the agent never writes to, and `start_refusal` (a plain reason) on a ticket that may not start a run |
| `tracker-list-issues` | `status`, `limit` | TicketSummary rows: the same fields without `body` |
| `tracker-comment` | `ticket_id`, `body`, `marker` | `comment_id`. A second call with the same `marker` updates that comment in place. A read-only tracker answers the read-only result instead. |
| `tracker-set-status` | `ticket_id`, `status` | the status. It converges: the ticket ends with exactly one `agent:*`-style status, whatever it had. A read-only tracker answers the read-only result instead. |
| `tracker-views` | none | `groups`, `sprints`, `default_group`, `default_sprint`: what the Start page offers as selectors. A tracker with one list answers empty lists and no selector shows. |
| `tracker-cache-evict` | optional `ticket_id` | `evicted`, the number of cached reads dropped: one ticket's, or all of them when no ticket is given. A tracker with no cache answers 0. Nothing is written to the tracker. |
| `codehost-get-digest` | `hint_paths` | `default_branch`, `files`, `readme`, `snippets`: the repo digest the plan call reads |
| `codehost-open-mr` | `ticket_id`, `branch`, `title`, `body` | an Mr: `id`, `url`, `branch`, `base`, `title`, `state`, `head_sha`. The same branch twice returns the one MR. |
| `codehost-get-mr` | `mr_id` | the Mr. `ci` is `passing`, `failing` or `pending` and is left out when there is no CI. `checks` lists `{name, state}` per check. `pipeline_url` links to the pipeline or failing check and is left out with `ci`. |
| `codehost-comment-mr` | `mr_id`, `body`, `marker` | `comment_id`, updated in place on a repeated `marker` |

The status values are `ready`, `running`, `needs-input`, `in-review`, `done` and `failed`.
An unknown status is a non-retryable 400.
The ids are strings, and the backend decides what they hold (a GitHub issue number, a JIRA key).
Writes must be idempotent, because Temporal retries an activity after a timeout and the retry must not duplicate a comment or a pull request.

## A read-only tracker

A tracker may be read-only, like `jira`: a person moves the ticket and the agent never writes to it.
It answers `tracker-comment` and `tracker-set-status` with HTTP 200 and `{"read_only": true, "applied": false, "message": "..."}`, and marks its tickets `read_only: true`.
That is a defined answer, not a failure: it is not retried, and the workflow records the write as skipped (the Comment step is `skipped`, `skipped` on the run lists each write, and the run page and the Tracker and MR strip say read-only).
`check-ports.sh` reads `read_only` from `tracker-get-issue` and asserts that shape instead of the write contract, and that the ticket is unchanged afterwards.
It is the one place a service that is not an n8n folder holds the rule, so `python/jira_tracker/acli.py` is an allowlist of the two `acli` read commands and the tests prove every write is refused before a process starts.

## The error contract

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

## The bar

A tracker or code host becomes a built-in when it:

1. passes `./scripts/check-ports.sh <tracker-url> <codehost-url> --ticket <id>` against a real sandbox, with `--branch <existing branch>` so the pull request operations run too;
2. passes the rate-limit assertions where failures can be injected (`--mock-admin`, which today means the mock service);
3. maps its failures to the error contract above;
4. takes its configuration from env only, with the names listed in a committed `.env.example`;
5. writes only to the one sandbox repo or project it is configured for.

A service that is not an n8n folder, like `local-backend`, clears the same bar against its own URL: `./scripts/check-ports.sh http://localhost:8300 http://localhost:8300 --ticket HOOK-102 --branch <branch in the repo>`, with the rate-limit assertions skipped.

`check-ports.sh` speaks only the neutral operations, so it is the same command for every backend.
It relabels the ticket it is given and puts it back as it found it.

## Listing stamps and the cache

Each row of `tracker-list-issues` carries a stamp: `read_at` (when the tracker was last read, the oldest read when a listing took several), `cached` (the answer came from a cache) and `stale` (the tracker could not be reached and the last answer is shown instead).
`list-issues` also takes `group`, `sprint` and `refresh`, and `refresh` skips the cache for that call.
The web app uses the stamp to mark a ticket that is shown from the cache only, and to warn above Start when a listing is stale.
A backend with no cache, such as the file tracker, answers `cached: false` and `stale: false`.
The JIRA tracker is the one that caches, and `python/jira_tracker/README.md` describes how.
