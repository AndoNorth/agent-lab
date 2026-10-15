---
status: approved
date: 2026-10-10
updated: 2026-10-15
issues: [2]
scope: [web, n8n, temporal, python, mock-apis]
---

# Ticket-to-MR agent PoC (n8n + Temporal + web app)

## Problem

The repo has n8n workflows and a Temporal dev server with a hello-world client and worker, but no example of the two working together behind a user-facing app.
There is nothing to show clients or colleagues that agent automation needs durable orchestration: human approval gates that wait days, retries on flaky APIs, token budgets, pause and cancel.
Building this against real JIRA, GitLab and LLM accounts would tangle debugging with third-party flakiness and cost.
We need a realistic, fully local PoC where everything inside the system is real and only the outermost external APIs are mocked, so the real integrations can be swapped in later without redesign.

## Goals

- A web app where a user picks a seeded ticket and a budget preset, presses Start, and then operates the run to completion: approve or reject the plan, approve or request changes on the MR, extend a budget, pause, resume, cancel.
- A Temporal workflow (`TicketToMrWorkflow`) owns run state: steps, two human gates, retries, per-phase and total token budget, pause and cancel.
- A durable run-rate cap (default 5 runs per hour) that refuses a start without creating a run.
- A shared LLM limit guard: when the LLM rate limit is reached, or the tokens left in its window are too low for the next call, every run pauses at its next LLM call and Resume stays locked until the limit resets, so inference is not over-used.
- n8n provides both the thin web-facing backend (API workflows) and every external integration (integration workflows). Temporal activities never call the mock APIs directly.
- Mock JIRA, GitLab and Anthropic-style LLM APIs with realistic shapes and stateful data, including failure injection.
- A run waiting at a gate survives closing the browser and restarting the worker.
- Swapping a mock for the real service needs only credential and base-URL changes in n8n, with no change to the web app, wrapper, workflow or activities.
- A Dev drawer in the app can inject failures, set mock latency, reset mock data, and link to the Temporal UI and n8n executions.

## Non-Goals

- Real JIRA, GitLab or LLM calls, and real code generation.
- Authentication or multi-user support. The PoC is local and single-user.
- Production serving of the SPA, TLS, or deploying outside the local compose stacks.
- A separate dollar cost cap. Tokens are enforced, cost is a derived display value.
- Retrying a failed run from the UI. A failed run is terminal and the user starts a new one.
- Merging the MR. Approving the MR means the human accepts the result, and the MR stays open. Listed under Out of Scope as a later option.
- Push updates (SSE or WebSocket). The UI polls. Listed under Out of Scope as a later option.
- Per-user rate caps. The cap is global for the single local user.

## Architecture / Design

### Layers and boundaries

```
Web app (React SPA, Vite dev server :5173, proxies /webhook -> :80)
  |  HTTP
  v
n8n "API" workflows               thin: validate, map, respond
  |  HTTP
  v
Python wrapper (FastAPI)          start / signal / query Temporal
  |  gRPC
  v
Temporal  <-->  Python worker     workflows + activities
                  |  HTTP
                  v
n8n "integration" workflows       the only place that knows JIRA / GitLab / LLM
                  |  HTTP (base URLs from env)
                  v
Mock APIs (FastAPI + SQLite)      JIRA v3, GitLab v4, Anthropic Messages shapes
```

| Layer | Owns | Does not own |
|---|---|---|
| Web app | Rendering, polling, user actions | Any run logic |
| n8n API workflows | Web-facing endpoints, input validation, response shaping | Business logic |
| Wrapper | Mapping HTTP to Temporal start, update, query, calling the rate limiter | Run state |
| Temporal run workflow | Run state machine, gates, retries, budgets, pause and cancel | Knowing any external API |
| Rate limiter workflow | Run-start cap, shared LLM block window | Run state |
| Activities | One external action each, error classification, reporting LLM limits to the rate limiter | Decisions |
| n8n integration workflows | JIRA, GitLab and LLM calls and their credentials | Run state |
| Mock APIs | Realistic stateful responses, failure injection, simulated token usage | Anything n8n or Temporal related |

### Repo layout and runtime

- `web/` - the SPA.
- `python/ticket_agent/` - `models.py`, `workflows.py`, `activities.py`, `worker.py`, `api.py` (wrapper). The existing `python/worker.py` and `python/start_workflow.py` stay as the getting-started example.
- `python/mock_apis/` - the mock service.
- `workflows/` - n8n workflow JSON, prefixed `api-` (web-facing), `int-` (integrations) and `lib-` (shared sub-workflows such as `lib-integration-response`, which turns an upstream response into the integration error contract). `scripts/deploy-workflows.sh` upserts them into n8n.
- `stacks/ticket-agent/compose.yaml` - runs wrapper, worker and mock APIs.
- All stacks join the external Docker network `ai-atm` (`docker network create ai-atm`), so containers reach each other by service name (`n8n`, `temporal`, `wrapper`, `mock-apis`). Temporal publishes only on `127.0.0.1`, which is why host addresses are not used. `stacks/n8n` and `stacks/temporal` already join it.
- Because n8n is on two networks, the n8n service carries the label `traefik.docker.network=n8n-compose_default`. Without it Traefik picks the wrong network and returns 504.
- Config by env var: `TEMPORAL_ADDRESS`, `N8N_BASE_URL`, `INTEGRATION_KEY`, `RATE_CAP_PER_HOUR`, and in n8n `MOCK_JIRA_URL`, `MOCK_GITLAB_URL`, `MOCK_LLM_URL`, `MOCK_ADMIN_URL` (the mock admin base URL, default `http://mock-apis:8000/_admin`, used only by the `api-dev-*` workflows), `WRAPPER_URL`.
- `INTEGRATION_KEY` is one shared secret that must match in `stacks/n8n/.env` and `stacks/ticket-agent/.env` (both gitignored, template in `.env.example`). Both compose files use `${INTEGRATION_KEY:?}`, so a stack refuses to start without it, and every key check rejects an empty header.
- n8n sets `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` so integration workflows can read the base URLs from `$env`.

### Versions and build tooling

- Versions in use: n8n 2.4.4, Temporal dev server 1.32.0 (image `temporalio/temporal:1.9.1`, where 1.9.1 is the CLI version), `temporalio` 1.34.0 for Python 3.12, FastAPI, httpx, Pydantic 2, pytest with pytest-asyncio.
- Workflow updates (used by the rate limiter) work on both the live dev server and the time-skipping test environment. This was verified with a probe workflow.
- n8n tooling in a Claude session:
  - The instance MCP server `n8n-mcp` exposes only `search_workflows`, `get_workflow_details` and `execute_workflow`. Use it to inspect and run workflows. It cannot create, edit, validate or publish them.
  - The `n8n-community` MCP server (`npx -y n8n-mcp`, needs `N8N_API_URL` and `N8N_API_KEY`) is the intended workflow builder: create, partial update, validate and autofix.
  - If `n8n-community` is unavailable, the fallback is the n8n REST API (`/api/v1/workflows`) with the API key.
  - A failure to start `n8n-community` with `ENOTEMPTY` is a corrupt npx cache. Delete the matching `~/.npm/_npx/<hash>` directory.
- Workflow files: the JSON in `workflows/` is the source of truth, named `api-*` for web-facing workflows, `int-*` for integrations and `lib-*` for shared sub-workflows. `./scripts/deploy-workflows.sh` deactivates, updates and reactivates each one, so an active workflow is never edited in place. Edits made in the n8n editor must be copied back into `workflows/*.json` by hand with the placeholders restored; do not use `export-workflows.sh` or `import-workflows.sh` for these workflows, because export writes `<id>.json` files with resolved ids and import would load the placeholder files as broken duplicates.
- Webhook conventions: production URLs only, a Respond to Webhook node for explicit status codes, and an `X-Integration-Key` check on every `int-*` webhook and on every call from n8n to the wrapper. The check is one shared Header Auth credential named `Integration Key`, set on the Webhook node of every `int-*` workflow and on the HTTP Request node of every call to the wrapper. n8n answers 403 without running the workflow when the header is missing or wrong.
- This section supersedes `.claude/CLAUDE.md`, `AGENTS.md` and `docs/n8n/README.md`, which still say `n8n-mcp` can build workflows. Correcting those docs is a separate change.

## Contracts

These are the single source of truth. Every component implements against this section.

### 1. Web to n8n (`/webhook/...`, JSON)

| Method and path | Request | Response |
|---|---|---|
| `GET /webhook/tickets` | - | `200 [{key, summary, type, priority, labels, project}]` |
| `GET /webhook/rate` | - | `200 {used, cap, window_s: 3600, resets_in_s, llm_blocked_until, degraded?}` (`llm_blocked_until` is a time or null. When the worker is offline, `used` and `resets_in_s` are null and `degraded` is true) |
| `POST /webhook/runs` | `{ticket_key, budget_preset: "25k"\|"50k"\|"100k"}` | `202 {run_id}` or `429 {error: "rate_cap"\|"llm_limit", used, cap, retry_after_s}` or `400 {error}` or `503 {error: "worker_unavailable"}` |
| `GET /webhook/runs` | - | `200 [RunSummary]` (a row has `state: UNKNOWN` and null spend when the worker is offline) |
| `GET /webhook/run?id=<run_id>` | - | `200 RunView` (with `degraded: true` when the worker is offline) or `404` |
| `POST /webhook/run-action` | `{run_id, action, payload?}` | `202 {state}` or `409 {error: "invalid_state"\|"rate_limited", state, resume_after?}` or `503 {error: "worker_unavailable"}` |
| `GET /webhook/dev/config` | - | `200 {failures: [Rule], latency_ms: {llm, jira, gitlab}, llm_tokens_per_minute, links: {temporal_ui, n8n}}` |
| `POST /webhook/dev/failures` | `Rule` or `{clear: true}` | `200` |
| `POST /webhook/dev/latency` | `{target, ms}` or `{reset: true}` | `200` |
| `POST /webhook/dev/llm-limit` | `{tokens_per_minute}` | `200` |
| `POST /webhook/dev/reset` | `{force?: true}` | `200` (resets mock data, not Temporal history) or `409 {error: "runs_active", active}` when runs are active and `force` is not set |

`action` is one of `approve_plan`, `reject_plan` (`payload.feedback`), `approve_mr`, `request_changes` (`payload.feedback`), `extend_budget` (`payload.tokens`, defaulting to the preset size), `pause`, `resume`, `cancel`.
A `resume` after a rate-limit pause is rejected with `409 rate_limited` until `resume_after`.
Route parameters are avoided in favour of query and body to keep the n8n webhook setup trivial.
The `api-dev-*` workflows (failures, latency, llm-limit, reset) call the mock `/_admin/*` endpoints directly, because those exist only on the mock. `api-dev-reset` first asks the wrapper `GET /runs/active` for the number of non-terminal runs. If it is above zero and `force` is not set, it responds `409 runs_active`. Otherwise it calls the mock `/_admin/reset`.

### 2. n8n to wrapper (HTTP, header `X-Integration-Key`)

- `POST /runs`, `GET /runs`, `GET /runs/{id}`, `POST /runs/{id}/actions/{action}`, `GET /rate`, and `GET /runs/active` (the count of non-terminal runs, used by `api-dev-reset`), with the same bodies and status codes as above.
- The wrapper maps `run_id` to the Temporal workflow id one to one.

### 3. Shapes

```
RunState = RUNNING | AWAITING_PLAN_APPROVAL | AWAITING_MR_REVIEW | PAUSED
         | BUDGET_EXCEEDED | FAILED | CANCELLED | COMPLETED
         | UNKNOWN            // set by the wrapper only, when the worker is offline and the state cannot be read
Step     = fetch_ticket | plan | approve_plan | implement | open_mr | review_mr | comment
StepStatus = pending | running | retrying | waiting | done | failed

RunSummary { run_id, ticket_key, summary, state, current_step, spent_tokens,
             total_tokens, cost_usd, started_at, updated_at }

RunView {
  run_id, ticket: {key, summary, type, priority},
  state, current_step,
  pause_requested, pause: null | {reason: "user"|"rate_limit", resume_after?},
  steps: [{step, iteration, status, attempts, started_at, duration_ms, tokens, cost_usd, last_error, feedback}],
  budget: {preset, total_tokens, spent_tokens, cost_usd,
           phases: {plan: {allowance, spent}, implement: {allowance, spent}}},
  gate: null
      | {kind: "plan", plan_md, confidence}
      | {kind: "mr", mr_url, summary, files_changed, commits}
      | {kind: "budget", phase, default_extend_tokens},
  retry: null | {step, attempt, max_attempts, last_error, next_retry_at},
  result: null | {mr_url, comment_id},
  error: null | {step, message},
  rate: {used, cap, llm_blocked_until},
  degraded            // true when the worker is offline and only describe() data is available; rate is then null
}

Rule { target: "llm"|"gitlab"|"jira", mode: "429"|"500"|"503"|"timeout",
       count?: int, until_cleared?: true }
```

- The UI badge set has nine entries: running, waiting for approval (both awaiting states), paused, retrying, budget exceeded, failed, cancelled, completed, and offline (for `UNKNOWN`).
- `feedback` on a step row is the reviewer text that caused that iteration (the `plan` row after a rejection, the `implement` row after a change request), and null otherwise. `commits` on the MR gate is the number of distinct commits on the run's MR.
- "Retrying" is not a `RunState`. It is shown when `state = RUNNING` and `retry` is non-null.
- The retry log shows, per step, the attempt count, the last error and the next retry time. Temporal does not record each failed attempt in history, so a per-attempt list is not available.
- `steps` has one row per execution. A re-plan, a re-implement after rework, and a repeated `open_mr` each append a new row with the next `iteration` number (starting at 1). Tokens and cost on a row cover that execution only, and `budget` holds the totals.
- `pause_requested` is true between a user `pause` and the step boundary where the state becomes `PAUSED`.

### 4. Wrapper to Temporal

- Task queue `ticket-to-mr`.
- `TicketToMrWorkflow.run(RunInput{ticket_key, preset})`, workflow id `run-<ticket_key>-<8 hex>`.
- Query `get_view` returns `RunView` without `rate`, without `degraded`, and without live retry info.
- The wrapper overlays live retry info from `describe().pending_activities` (`attempt`, `last_failure`, next scheduled time): the top-level `retry` block, and `status = retrying` plus `attempts` on the matching step row. It also adds the `rate` block.
- One update, `act(action, payload) -> {state}`, handles all eight actions (`approve_plan`, `reject_plan(feedback)`, `approve_mr`, `request_changes(feedback)`, `extend_budget(tokens)`, `pause`, `resume`, `cancel`). Its validator rejects an action that does not apply to the current state with `ApplicationError(type="invalid_state")`, and a `resume` before `resume_after` with `ApplicationError(type="rate_limited")`. The wrapper maps these to `409`. There is no separate pre-check and no race.
- Queries and updates need a running worker. The wrapper gives every call that needs one (queries, updates, `try_acquire`, `status`) a 3s timeout, so no call hangs past it. On timeout:
  - `GET /runs/{id}` returns a degraded `RunView` built from `describe()`: `degraded: true`, `state: UNKNOWN`, no gate, no `rate`.
  - `GET /runs` returns, for each run whose query timed out, a row with `state: UNKNOWN` and null spend.
  - `GET /rate` returns `200 {used: null, cap, window_s, resets_in_s: null, llm_blocked_until: null, degraded: true}`.
  - `POST /runs` and `POST /runs/{id}/actions/{action}` return `503 {error: "worker_unavailable"}`, and no run is started.
  - The UI shows a "worker offline, runs are safe" banner, the `offline` badge for `UNKNOWN`, and no actions.
- Run list: list workflows of type `TicketToMrWorkflow`, then query each in parallel with the same 3s timeout. Fine at PoC scale.
- `RateLimiterWorkflow` (id `rate-limiter`, same task queue) holds a one-hour sliding window of run starts and `llm_blocked_until`, the time until which the LLM must not be called. Its handlers:
  - update `try_acquire(run_id) -> {allowed, used, cap, retry_after_s, reason}`. It refuses with `reason: "llm_limit"` while `llm_blocked_until` is in the future, and with `reason: "rate_cap"` when the window is full.
  - update `report_llm_limit(blocked_until)`, which keeps the later of the old and new values.
  - query `status -> {used, cap, resets_in_s, llm_blocked_until}`, which backs `GET /rate` and the `rate` block without using a slot.
- The wrapper starts the limiter at startup and before each `try_acquire`, with `id_conflict_policy=USE_EXISTING`, so a fresh Temporal volume or a terminated limiter recovers by itself.
- The limiter waits for `workflow.all_handlers_finished` before continue-as-new, and carries the window and `llm_blocked_until` across. The wrapper starts the run only when `try_acquire` allows it. A start that fails after a granted slot still consumes it.

### 5. Activities to n8n integration webhooks

All are `POST {N8N_BASE_URL}/webhook/int/<name>` with `X-Integration-Key`.

| Activity | Webhook | Input | Output |
|---|---|---|---|
| `fetch_ticket` | `jira-get-issue` | `{ticket_key}` | `{key, summary, description, type, priority, labels, acceptance_criteria}` |
| `llm_plan` | `llm-plan` | `{ticket, feedback?, max_tokens}` | `{plan_md, confidence, usage: {input_tokens, output_tokens}, rate_limit: {tokens_remaining, tokens_reset_at}}` |
| `llm_implement` | `llm-implement` | `{ticket, plan_md, feedback?, max_tokens}` | `{summary, files_changed: [{path, additions, deletions}], diff, usage, rate_limit: {tokens_remaining, tokens_reset_at}}` |
| `open_mr` | `gitlab-create-mr` | `{run_id, ticket_key, title, description, diff}` | `{mr_iid, web_url, branch, commit_sha}` |
| `comment_ticket` | `jira-comment` | `{ticket_key, body}` | `{comment_id}` |
| (not an activity) | `jira-search` | `{project?, jql?}` | `[{key, summary, type, priority, labels, project}]` |

- `api-tickets` calls `jira-search` over HTTP (`http://localhost:5678/webhook/int/jira-search`, authenticated with the same `Integration Key` credential), because a webhook workflow cannot be run by an Execute Workflow node. JIRA stays known only to `int-*` workflows.

- The branch is per run: `agent/<ticket_key>-<suffix of run_id>`. `open_mr` is idempotent per branch. If the branch already exists (a retry after a partial chain, or a second call after Request changes), `gitlab-create-mr` reuses it, pushes the commit only when it is new, and returns the existing MR for that branch. A second run on the same ticket gets its own branch and MR.
- Integration error contract: on failure the workflow responds with the upstream HTTP status and `{error: {status, retryable, retry_after_s?, message}}`.
- The activity wrapper maps 5xx and timeouts to a retryable `ApplicationError`, and a 429 from JIRA or GitLab to a retryable one that honours `retry_after_s` through `next_retry_delay`. Other 4xx are non-retryable.
- LLM limit guard. Each LLM activity first reads the limiter `status`. If `llm_blocked_until` is in the future it raises a non-retryable `ApplicationError(type="LlmRateLimited")` carrying `blocked_until`, without calling n8n. After each LLM call, if `rate_limit.tokens_remaining` is below `LLM_MIN_TOKENS_LEFT` (default 2000), the activity calls `report_llm_limit(tokens_reset_at)` and still returns its result. On a 429 from the LLM the activity calls `report_llm_limit(now + retry_after_s)` and raises `LlmRateLimited`. The `int-llm-*` workflows must pass the response headers through as `rate_limit`.

### 6. n8n integration workflows to mock APIs

- JIRA: `GET /rest/api/3/issue/{key}`, `GET /rest/api/3/search?jql=...`, `POST /rest/api/3/issue/{key}/comment`.
- GitLab: `POST /api/v4/projects/{id}/repository/branches`, `POST /api/v4/projects/{id}/repository/commits`, `POST /api/v4/projects/{id}/merge_requests`. `gitlab-create-mr` chains these, treats `400 Branch already exists` as success, and looks up an existing MR by source branch.
- LLM (slice 2 as built: a minimal Ollama-backed mock, see Rollout): `POST {MOCK_LLM_URL}/v1/chat/completions` in the proxy shape (`choices[0].message.content`, `usage.prompt_tokens` and `completion_tokens`, `model`). The `int-llm-*` workflows map it to the activity contract above. The shape below and its rate-limit headers arrive with the guardrails slice. Target shape: `POST /v1/messages` in the Anthropic Messages shape, with `usage.input_tokens` and `usage.output_tokens`, the `anthropic-ratelimit-tokens-remaining` and `anthropic-ratelimit-tokens-reset` response headers, and `retry-after` on a 429.
- Error shapes follow the real services, for example the Anthropic `{"type":"error","error":{"type":"rate_limit_error",...}}` body with a `retry-after` header on 429, and `{"message":"500 Internal Server Error"}` from GitLab.
- Admin, mock only, relative to `MOCK_ADMIN_URL` (so served by the mock at `/_admin/...`): `POST /failures`, `POST /latency`, `POST /llm-limit`, `POST /reset`, `GET /config`.
- n8n credentials are Header Auth credentials holding dummy tokens. Going real means replacing the token and the base-URL env var.

## Workflow design

### Happy path and gates

```
fetch_ticket -> plan -> [GATE plan] -> implement -> open_mr -> [GATE mr] -> comment -> COMPLETED
                  ^         | reject_plan(feedback)        ^       | request_changes(feedback)
                  +---------+                              +-------+  (back to implement)
```

- Gates wait on a signal with no timeout. The run stays `AWAITING_*` for as long as it takes, and costs nothing while waiting.
- Reject and Request changes loop back with the feedback appended to the next LLM input. Rework tokens count against the budget.
- `comment` posts the MR link and a summary to the ticket, then the run completes.

### Budget

- Presets with a fixed phase split baked in:

| Preset | Plan allowance | Implement allowance |
|---|---|---|
| 25k | 5k | 20k |
| 50k | 10k | 40k |
| 100k | 20k | 80k |

- Plan covers `plan` and re-plans. Implement covers `implement` and rework. The total is the sum, tracked alongside the phases.
- Before each LLM call the workflow computes `remaining = allowance - spent`. If `remaining` is below `MIN_LLM_TOKENS` (default 500) it does not call the LLM and the state becomes `BUDGET_EXCEEDED` for that phase. Otherwise the activity receives `max_tokens = remaining`. The mock may still overshoot, because large tickets are seeded to do so.
- After each LLM activity the workflow adds the reported usage. If `spent` is greater than the allowance, the state becomes `BUDGET_EXCEEDED` with the exceeding phase.
- The overshooting result is kept and not redone. `extend_budget` adds tokens to that phase and the total, then the run continues from where it stopped. If the extension still leaves `remaining` below `MIN_LLM_TOKENS` before the next LLM call, the state becomes `BUDGET_EXCEEDED` again. `cancel` ends it.
- Cost is `usage x` fixed mock per-token rates held in worker config, and is display only.

### Pause and cancel

- `pause` is valid in `RUNNING`. It sets `pause_requested`. At the next step boundary the state becomes `PAUSED`, and an in-flight activity (including its retries) finishes first. A second `pause` while `pause_requested` is set is accepted and changes nothing. `resume` returns to `RUNNING` at `current_step`. There is no stored pre-pause state, because a user pause is only entered from `RUNNING`.
- `cancel` is valid in every non-terminal state. The workflow runs activities with `cancellation_type=ABANDON`, so cancel stops waiting at once and ends the run in `CANCELLED`, even in the middle of retries. The abandoned call may still finish at the mock, and its result is discarded.

### LLM rate-limit pause

- The shared guard (Contract 4 and 5) makes every run stop at its next LLM call while `llm_blocked_until` is in the future. A run at a gate or in a non-LLM step is not interrupted until it reaches an LLM call. An LLM call already in flight finishes.
- A run that gets `LlmRateLimited` goes to `PAUSED` with `pause: {reason: "rate_limit", resume_after}`. `resume` is rejected with `rate_limited` before `resume_after`. After it, the user presses Resume and the run repeats the LLM step. That step asks the guard again, and pauses again if the limit is still active.
- New starts are refused with `429 llm_limit` while the limit is active.
- The limit protects inference cost: no run keeps calling the LLM while the provider window is exhausted, or about to be.

### Retries

| Activities | Policy | Non-retryable |
|---|---|---|
| `llm_plan`, `llm_implement` | initial 2s, x2, max interval 30s, 5 attempts, 60s start-to-close | 400, 401, invalid request, `LlmRateLimited` (handled by the rate-limit pause) |
| `fetch_ticket`, `open_mr`, `comment_ticket` | initial 3s, x2, max interval 20s, 5 attempts, 20s start-to-close | 404 (unknown ticket), other 4xx except 408 and 429 |

- When attempts are exhausted the run goes to `FAILED` with `error.step` and `error.message`.
- A non-retryable error fails fast to `FAILED`.

### Determinism and durability

- The workflow uses `workflow.now()` and no I/O. All I/O is in activities.
- Stopping the worker mid-run and restarting it resumes the run. This is the durability demo.

## Web app

- Stack: React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query. Dev only: Vite proxies `/webhook` to `http://localhost`, so no CORS setup is needed. Production serving is out of scope.
- Polling: `GET /webhook/run` every 2s while the state is non-terminal, with a manual Refresh button. List and rate poll at a slower interval.
- Theme (locked): dark ops console. Monospace, 4px radius, uppercase tracked labels, green primary, high-contrast status colours. Follows the system colour scheme with a light and dark toggle in the top nav. A light variant has separately tuned status colours. Comfortable density.
- Screens:
  - Start: seeded ticket list grouped by project, budget preset chooser. Start is disabled until a preset is chosen. Shows the total cap, its phase split and runs this hour against the cap. A `429` keeps the user's selections and shows the cap message.
  - Run detail: 240px timeline rail on the left, action panel on top of the main column, then meters, then tabs for retry log and details. The rail shows one row per `steps` entry, so a re-plan or rework appears as a new iteration.
  - Run list: all runs with status badge and spend.
- Action panel by state, always with a pre-selected default so one click moves the run on:

| State | What the user sees | Actions |
|---|---|---|
| `RUNNING` | step progress, meters ("Pausing" while `pause_requested`) | Pause, Cancel |
| `AWAITING_PLAN_APPROVAL` | plan, confidence | Approve (default, focused), Reject with feedback |
| `AWAITING_MR_REVIEW` | MR link, summary, files changed | Approve (default), Request changes |
| `BUDGET_EXCEEDED` | phase, spend vs allowance | Extend (pre-filled with preset size, default), Cancel |
| `PAUSED` | paused marker, reason, and for a rate-limit pause a countdown to `resume_after` | Resume (locked until `resume_after` for a rate-limit pause), Cancel |
| `FAILED` | error and step | none (start a new run) |
| `CANCELLED`, `COMPLETED` | totals, MR link on completion | none |
| `UNKNOWN` | last known data and a "Worker offline" banner | none |

- Reject and Request changes open a Dialog with free text and quick chips (too vague, wrong scope, missing tests). A chip fills the text box.
- Narrow screens (under 720px): action panel on top, timeline collapses to an accordion, Pause and Cancel stay in a sticky bar.
- Dev drawer: a 340px right-hand Sheet with failure toggles (target, mode, next N calls or until cleared), per-target latency sliders with a restore-defaults button, an LLM tokens-per-minute setting, reset mock data (it asks for confirmation when runs are active), and links to the Temporal UI and the n8n execution list.
- Banners: "LLM limit reached, runs pause at their next LLM call until HH:MM" while `rate.llm_blocked_until` is set, and "Worker offline, runs are safe" when `degraded` is true.

## Mock APIs and seed data

- FastAPI service, state in SQLite on a volume, so tickets, branches, MRs and comments persist and the UI shows real changes.
- The LLM mock reads the ticket key from the prompt text and applies that ticket's hidden `sim` profile (small, medium, large, ambiguous) to decide token usage and plan quality. No extra request field is needed, which keeps the request shape realistic.
- Latency is a per-target setting. LLM defaults to 4500 ms with plus or minus 75% jitter (about 1-8s), and JIRA and GitLab to 300 ms. Each target is adjustable from the Dev drawer, and `reset: true` restores the defaults.
- The LLM mock keeps a per-minute token window (default 30000 tokens, adjustable from the Dev drawer). It sends `anthropic-ratelimit-tokens-remaining` and `anthropic-ratelimit-tokens-reset` on every response, and answers 429 with `retry-after` when the window is exhausted. A Rule with target `llm` and mode `429` forces the same response.
- Failure rules are applied inside the mock, so every injected error travels the full real path (mock, n8n, activity, Temporal retry).
- The `timeout` mode holds the connection open longer than n8n's HTTP Request timeout (30s). The `int-` workflow catches the timeout and answers `504` with `{error: {status: 504, retryable: true, message}}`.
- Seed tickets (project, key, size):
  - `HOOK`: 101 backoff on delivery (medium), 102 HMAC signature (small), 103 dead-letter queue (large), 104 delivery log endpoint (medium).
  - `BILL`: 201 prorate on plan change (large), 202 PDF invoice (medium), 203 currency field migration (small), 204 email receipt (medium).
  - `AUTH`: 301 TOTP login (large), 302 password reset link (medium), 303 login rate limit (small), 304 session list and revoke (medium).
  - `BUG`: 401 invoice rounding (small), 402 retries after endpoint disabled (medium), 403 login 500 on `+` in email (small), 404 vague checkout flake (ambiguous).
- Built-in demo behaviour on every reset:
  - BUG-404 returns a low-confidence plan first and a good plan after feedback, so Reject with feedback is natural.
  - BILL-201 and AUTH-301 overshoot the implement allowance of the smaller presets, which trips the budget gate.
  - Every HOOK-103 run gets a one-shot GitLab 500 on its first `open_mr` (tracked per branch, so per run), so a retry shows without any injection.
- Descriptions, acceptance criteria, labels and priorities are written to look like real work.

## Validation

- Workflow tests with the Temporal Python time-skipping test environment and fake activities: happy path, plan reject loop, MR change loop, budget exceed and extend, budget exceed and cancel, retryable and non-retryable failures, pause and resume, cancel from each state, cancel during retries, pause requested during an activity, an action in the wrong state rejected as `invalid_state`, `resume` before `resume_after` rejected, two runs pausing on a shared LLM limit, and an extension that is too small re-entering `BUDGET_EXCEEDED`.
- Rate limiter workflow tests: window counting, refusal with `retry_after_s`, `report_llm_limit` keeping the later time, `status` not consuming a slot, start-if-absent after the limiter is terminated, continue-as-new retaining state with an update in flight.
- Mock API contract tests (FastAPI test client): response shapes for the endpoints in contract 6, failure rule modes, `usage` accounting per sim profile, reset restoring seed data, the token window headers and 429 with `retry-after`, the `timeout` mode, and per-target latency.
- n8n smoke script (curl): each API and integration webhook against the live mock, checking status codes and the integration error contract, an empty `X-Integration-Key` being rejected, `jira-search`, and `timeout` returning 504.
- Web: component tests for the state to action panel mapping and badge mapping, plus one browser smoke test of start, approve, approve.
- Tests do not depend on wall-clock time. Mock latency is set to 0 in tests.

## E2E / Manual QA

Predicted outcomes, to be run against the live stack and then appended as "Observed results" in this file.

| Case | Expected | Why |
|---|---|---|
| HOOK-102, 50k, approve all gates | `COMPLETED`, MR visible in mock, comment on ticket | happy path |
| BUG-404, reject plan once with chip | second plan is good, run completes | seeded plan behaviour |
| BILL-201, 25k | `BUDGET_EXCEEDED` in implement, Extend resumes without redoing the call | overshoot kept |
| HOOK-103, any preset | retry visible on `open_mr` (attempt 2), run completes | seeded one-shot 500 |
| Two runs active, inject LLM 429 (or lower the token window) | both runs pause at their next LLM call, Resume is locked, new starts get `429 llm_limit`, and after the reset Resume works | shared LLM limit guard |
| Inject JIRA 429 x3 | retries honouring `retry_after`, then proceeds | JIRA 429 is retryable |
| Inject JIRA 503 until cleared, press Cancel during retries | `CANCELLED` within seconds | cancel abandons retries |
| Two runs on HOOK-103 | each shows one GitLab 500 retry, and each has its own branch and MR | per-run branch |
| Stop the worker and watch the UI | "Worker offline" banner, `offline` badges, Start page shows the cap only, a start returns 503 and creates no run, no hung page, and runs resume after restart | degraded read path |
| Inject JIRA 503 until cleared | retries, then `FAILED` after 5 attempts | retries exhausted |
| Start a 6th run within an hour | `429`, no run created, selections kept | rate cap |
| Stop worker at a gate or mid-step, restart | run resumes where it was | durability |
| Close the tab at a gate, reopen from run list | gate still waiting | durability |
| Cancel while waiting at a gate | `CANCELLED` | cancel from any state |

### Observed results (slice 2)

Run on the live stack against the real Ollama (`gemma4:e2b`), with the web app at 1280px.

| Case | Observed |
|---|---|
| HOOK-102, 50k, approve both gates | Stopped at both gates until approved, then `COMPLETED` |
| Reject the plan with the "Too vague" chip plus detail | `plan` #2 with the feedback quoted on the row, and a different plan |
| Request changes with the "Missing tests" chip | `implement` #2 and `open_mr` #2, the same MR url, "2 commits" |
| Close the tab at the plan gate, restart the worker, reopen the run URL | Same plan and buttons, no second plan call, Approve moved the run on |
| `approve_mr` at the plan gate, a repeated approve, an action on a finished run | 409 `invalid_state` each time, run unchanged |

## Rollout / Implementation slices

Each slice gets its own implementation plan.

1. **Skeleton end to end.** Shared network, wrapper, worker, minimal mock, n8n `runs`, `run`, `tickets` workflows, a workflow with stub steps, a bare SPA (start, status). Proves the layering before more is built.
2. **Human gates.** Plan and MR gates, the `act` update, feedback loops, `run-action` workflow, action panel. As built:
   - `act` registers only the four gate actions. Anything else is a 400 `unknown_action` at the wrapper, so `cancel`, `pause`, `resume` and `extend_budget` stay with slice 3. A reject or change request needs 1 to 2000 characters of feedback, else 400 `invalid_payload`.
   - A finished run answers an action with 409 `invalid_state`, and an unknown run with 404.
   - A minimal mock LLM lands here, because the gates need real plan and MR text: `mock_apis/llm.py`, backed by the host Ollama (`gemma4:e2b`, `think: false`, native `/api/chat`). Modes `pass`, `fail` (500, so retries show) and `fixed` (a canned reply that quotes the feedback, no model), toggled at `/_admin/llm-mode`. Tests and scripts use `fixed`. `ollama-relay` lets a container reach a loopback-only Ollama.
   - `int-llm-plan` and `int-llm-implement` are real hops. The reject and request-changes loops count tokens for display only, and enforcement stays in slice 3.
   - `open_mr` and `comment_ticket` are still stubs. The stub MR is the same for every call of a run, and the commit sha changes with the diff, so a change request adds a commit to the same MR. JIRA writebacks and the full mock GitLab are a later slice.
3. **Guardrails.** Worker-offline behaviour from the offline section (`POST /runs` returns `503 worker_unavailable` and starts no run; `GET /runs/{id}` returns a degraded 200 `RunView` from `describe()`; both deferred from slice 1, where start returns 202 and read returns 503), budgets and gate, rate limiter workflow with the shared LLM limit guard, retry policies and error contract, pause and cancel, Dev drawer and failure injection.
4. **Polish.** Full seed data and demo behaviours, final theme and badges, narrow layout, demo script.

Rollback: stop the stacks, revert `stacks/n8n/compose.yaml` and `stacks/temporal/compose.yaml` to their earlier state (this removes the `ai-atm` network, the Traefik label, `N8N_BLOCK_ENV_ACCESS_IN_NODE` and the key), recreate n8n and Temporal, run `docker compose -f stacks/ticket-agent/compose.yaml down -v`, then `docker network rm ai-atm`. Exported files in `workflows/` can stay or be deleted.

## Open Questions

- ~~n8n 2.x may block `$env` in nodes.~~ Env access is enabled with `N8N_BLOCK_ENV_ACCESS_IN_NODE=false`. Confirm an HTTP Request node reads `$env.MOCK_JIRA_URL` in slice 1.
- ~~Shared Docker network name and how the stacks join it.~~ Network `ai-atm`, applied to the n8n and temporal stacks. The ticket-agent stack joins it too.
- ~~Do workflow updates work on the dev server?~~ Yes, verified on the live server and the time-skipping environment.
- Per-attempt retry history is unavailable from Temporal. If the per-attempt log in the original user story is wanted, the worker would have to record attempts itself (for example in the mock service or a small store). Currently out.
- The total budget equals the sum of the phase allowances, so the total check is redundant until a preset where they differ. Keep as designed, or define the total as separate headroom.
- Final status hex values and badge icons are placeholders in the mockups and are finalised at build time.
- The mock's default LLM window (30000 tokens per minute) and the thresholds `MIN_LLM_TOKENS` (500) and `LLM_MIN_TOKENS_LEFT` (2000) are guesses. Tune them in slice 3 so the pause is easy to trigger in a demo.

## Out of Scope

- Retry-from-failure and rerun-with-same-inputs controls.
- Push updates (SSE or WebSocket), and merging the MR once real integrations land.
- Real integrations (the next phase after this PoC), real code generation through an agent server, and SPA production hosting.
- A cost cap separate from tokens.
- Multiple users, auth, and per-user rate caps.

## References

- Existing Temporal example: `python/worker.py`, `python/start_workflow.py`, `stacks/temporal/compose.yaml`.
- n8n stack: `stacks/n8n/compose.yaml`; repo conventions: `.claude/CLAUDE.md`, `.claude/rules/git-conventions.md`.
- UI user story (locked decisions): `docs/design/ui-user-story.md`.
- UI theme, tokens and layout (locked decisions): `docs/design/ui-theme.md`.
- Original design-session mockups (untracked scratch in the main checkout): `.lavish/ui-user-story.html`, `.lavish/ui-theme-layout.html`.
