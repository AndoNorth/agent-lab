---
status: draft
date: 2026-12-30
updated: 2026-12-30
issues: [182]
scope: [metrics, web, runner, gateway, workflow]
---

# Metrics: what the factory measures about itself, and the API both sides of the web app read

Part of the Factory UX epic (#182), serving the metrics part of [direction.md](direction.md).

## Problem

The web app is about to have two sides: an operations side that shows the work and the resources it uses, and a self-improvement side that shows how the AI workspace is doing and what to change in it.
Both need numbers, and today the numbers are scattered.

- The step rows live in the Temporal workflow state and are gone from the run list once the workflow is old.
- `run.json` is written when a run ends, but it keeps only part of a step row: no cost, no start time, no error text, no tool calls.
- The inference gateway keeps one ledger row per model call, keyed by run and job, and answers one run's token total, for the jobs routed through it. The `hc` harness does not route through it.
- Nothing records how much of the computer the factory uses, because the `hc` session name, the worktree and the process tree carry no run id that a monitor can filter on.
- Nothing stores guard denials, and a failed step's error text is not in `run.json`, so the self-improvement side has little to learn from.

Without one settled place and one API, each side builds its own reader and the two disagree.

## Goals

- Four metric groups, each metric defined by its source and its formula: resources, flow, cost and workspace.
- A dispatch pattern that tags everything a run causes with its run id, so the factory's work and resources filter from other use of the same computer.
- One place the metrics are stored, how long each kind is kept, and one API that both sides read.
- Build stories that deliver this in small steps, each shippable alone.

## Non-Goals

- Alerting, paging or budgets that stop a run. The budget and the per-run allowance already exist and stay as built.
- Sign-in and per-person views. Who acted is the later shared-use epic.
- Tracing inside a model session. The full tool-call trace stays on the runner, fetched by job id.
- A metrics server such as Prometheus. The reasoning is under "Where metrics are stored".

## What exists today

| Source | What it holds | What it lacks |
| ------ | ------------- | ------------- |
| `StepRow` in `python/ticket_agent/models.py` | `step`, `iteration`, `status`, `attempts`, `started_at`, `duration_ms`, `tokens`, `cost_usd`, `last_error`, `feedback`, `detail` (`model`, `input_tokens`, `output_tokens`; for a harness job `job_id`, `turns`, `tool_calls`) and `answers` | It lives in workflow state, so it is gone once the workflow is old. Every gate is a row of its own (`approve_plan`, `review_mr`, `approve_investigation`, `approve_spec`, `answer`, `answer_decisions`), whose `started_at` is when the gate opened and `duration_ms` the wait. |
| `run.json`, written by the `record_run` activity when a run ends or fails | engine version, outcome, ticket, owner, pipeline, per step `step`, `iteration`, `status`, `attempts`, `duration_ms`, `tokens`; `rounds`, `spec_revisions`, `investigation_reworks`, `decision_answers`, `recommendation_overrides`, `gate_actions` (`action`, `by`, `at`), `tokens`, `cost_usd`, `error` | Per step `cost_usd`, `started_at`, `last_error` and `detail`. |
| The gateway ledger, `calls` table in `python/inference_gateway/ledger.py` | per model call `ts`, `run_id`, `job_id`, `step` (`plan` or `implement`), `model`, `input_tokens`, `output_tokens`, `status`, `estimated`; `GET /runs/{run_id}/usage` returns one run's or job's totals | No cost, no cache tokens, no list of calls over the API, and no clean-up of old rows. It holds only calls routed through the gateway: see below. |
| The harness, `python/agent_runner/harness/hc_dispatch.py` | One `hc` session and one git worktree per job, under `~/.lab/worktrees` on the lab host | The session is named `j` plus 12 random hex characters, so nothing ties it to a run. It starts `claude -p` with the subscription token and no `ANTHROPIC_BASE_URL` (`hc_dispatch.py`), so its model calls never reach the gateway. |

Two facts the design leans on.
The job id is already `<run_id>-<step>-<n>` (`workflows.py` builds it for every step), so ledger rows of gateway-routed jobs can be summed by run. A retried attempt reuses its job id, and the ledger's `step` column reads only `plan` and `implement` off it, so the ledger story widens that to every step name.
The `hc` harness, which runs the subscription runs, leaves no ledger rows at all. Claude usage per job therefore comes from the step rows (`tokens` and `detail`, which carry run, job, model and cache tokens), and the ledger is the source only for jobs routed through the gateway.
The workflow already records step cost in `StepRow.cost_usd`, from `python/ticket_agent/budget.py` list prices, so cost does not need a second price table.

## The dispatch pattern: one run id on everything a run causes

The wrapper sets the run id when it starts a run.
The same id is stamped on each thing the run starts, so any of them points back to the run, and a monitor can sum by it.

| What | Today | Tag |
| ---- | ----- | --- |
| `hc` session name | `j` + random hex | `sfct-<job_id>-<attempt>`, where `<job_id>` is `<run_id>-<step>-<n>` and `<attempt>` is 4 random hex characters per attempt. A retried attempt reuses its job id, and a name that is only the job id would collide with what a lost or half-cleaned attempt left, so the suffix stays. |
| Process scope | none | The session command is wrapped in a transient scope named `sfct-<job_id>-<attempt>.scope`, one scope per job, so its CPU and memory are the scope's own counters, and one run is the scopes matching `sfct-<run_id>-*`. |
| Worktree | `~/.lab/worktrees/<random>` | `~/.lab/worktrees/<run_id>/<step>-<n>-<attempt>`, so one folder per run under the one factory folder, and `du` or a monitor's working-folder match sums a run. |
| Branch in the template repo | `run/<random>` | `run/<job_id>-<attempt>` |
| Claude usage | Gateway-routed jobs have ledger rows carrying run and job. `hc` jobs have none | Per job from the step rows, whose `detail.job_id` is the job id. The ledger is a second source for gateway-routed jobs. The job id format is the contract, and it gets a test. |

How a monitor reads it.
The captain's Infinitary dashboard attributes CPU and memory to tasks by process roots and working folders.
The factory is attributed the same way: a process belongs to the factory when it is in a scope named `sfct-*` or its working folder is under the factory's worktree folder, and it belongs to a run by the id in that name.
Anything else on the computer, including the captain's own Claude sessions, is "other".

Where a scope cannot be made.
On a lab host without a user service manager, the harness starts the session as its own process-group leader and records the group's root pid and its working folder in the job record, and the sampler follows the process tree from that root.
The tag in the folder name still holds, so a working-folder match works on every host.
The sampler reports which method it used, so a number never silently means two things.

## The four metric groups

Each metric below names its source: step rows (S), `run.json` (R), the gateway ledger (L), the host sampler (H), or the workspace events (W) that this design adds.
"New" means the field is not recorded today and a build story records it.

### 1. Resources

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Host CPU and memory | Whole-computer CPU percent and memory used, sampled every 15 seconds | H, new |
| The factory's share | Sum of the CPU and memory of `sfct-*` scopes (or process-tree roots), divided by the host totals | H, new |
| Share per run | The same sum for one run's scopes | H, new |
| Claude usage | Tokens and cost per job and per run in the window, summed from the step rows. The ledger adds requests for gateway-routed jobs only. | S, R, L for gateway jobs |
| Claude share | The factory's Claude tokens (step rows whose `detail.model` is a Claude model, so local models routed through the gateway are left out) divided by those tokens plus the other Claude Code tokens on the lab host in the window. The other tokens are read from the host's local Claude Code session logs, outside the `sfct-*` worktrees. The captain chose this in round 2 question 3. | S, H new |

### 2. Flow

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Runs in flight | Runs whose state is not `COMPLETED` or `CANCELLED`, split into running, waiting on you (the five gates before the merge request, `BUDGET_EXCEEDED`, `FAILED` and `PAUSED`, the board's Waiting on you states) and in review (`AWAITING_MR_REVIEW`). The code keeps a `FAILED` run open for a restart or a cancel, and every pause waits for a person's Resume. | live run view |
| Time per step | `duration_ms` per step name, as median and 90th percentile over a window. Gate rows are left out. | S, R |
| Waits at gates | `duration_ms` of the gate rows, per gate step | S, R |
| Rework loops | Count of `gate_actions` whose action is `reject_plan` or `request_changes` (the send-backs), per run. Question rounds are shown as their own number, not as rework. | R |
| First-pass success | Of the ended runs (`COMPLETED` or `CANCELLED`), the share with outcome `COMPLETED`, zero send-backs and no step with `attempts > 1` | R |
| CI fix attempts | Count of `watch_ci` rows with `iteration > 1` per run | S, R |

### 3. Cost

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Tokens and cost per run | `tokens` and `cost_usd` of the run | R |
| Per step | The same per step row. Step `cost_usd` is not in `run.json` today and is new there. | S, R new |
| Per merged PR | Cost of a run whose outcome is `COMPLETED` and whose merge request was merged, plus the cost of earlier failed or cancelled runs of the same ticket. The run ends at the merge request review gate today, so the merged state needs the code host's answer, which the story that adds this metric reads. | R, new link |
| Ledger check | For gateway-routed jobs that started inside the retention window, the ledger's total beside the step rows' `detail` `input_tokens` plus `output_tokens`. `run.json` tokens also hold cache tokens, which the ledger does not, so they are not compared. A gap above 5 percent is a warning, and an `estimated` call is marked estimated. | L, S |

### 4. Workspace

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Agent, skill and pipeline use | Per pipeline id: count of runs, from `run.json`. Per agent and per skill: these wait. No run records an agent name today, because a pipeline step's `agent:` is parsed and never read, and `hc` sessions get no Skill tool, so a trace holds no skill call. They are filled once steps run as their named agent and a session can invoke a skill. | R; agent and skill wait |
| Guard denials | Tool calls the workspace's hooks or the allow list refused, by rule | W, new |
| Preflight failures | Failed `preflight` step rows, whose `last_error` carries the `FAIL` lines that name the failing checks | S, R new |
| Failure reasons by step | Count of failed step rows by step and by the error kind in `last_error` (`timeout`, `harness_error`, a validation error and so on) | S, R new |

W events are guard denials only. They come from the runner, which already reads the session's event stream for the trace (`python/agent_runner/trace.py`).
The runner keeps each job's trace for 24 hours only, so the workflow adds each harness job's denials with an activity right after that job, and the activity writes the run-level `workspace-events.json` as an engine artifact from the worker, which holds the artifact key as `record_run` does for `run.json`. Building it at run end would lose jobs older than 24 hours when a later gate waits with no timeout. The activity writes only when the job had denials, because the store refuses a name's 21st version and a run with reworks and CI fixes can reach it. Like `record_run`, the write is best effort: a refused or failed write is logged and never changes the run's outcome. Artifact names have one writer from a fixed table, so story 6 adds the name to `python/agent_runner/artifacts.py` and its row to [sdlc/artifacts.md](sdlc/artifacts.md).
Denials are read from the trace's tool results and hook output, so a lab with no hooks reports zero, not an error.

## Where metrics are stored

Recommendation: one SQLite file, `metrics.db`, written by the wrapper. The wrapper has no writable volume today (its compose service mounts only read-only seeds and pipelines, and the artifacts volume is the runner's), so story 2 adds a wrapper data volume.

| Table | One row per | Filled from |
| ----- | ----------- | ----------- |
| `runs` | Run | `run.json` when it is written, plus the live view while the run is in flight |
| `steps` | Step row | `run.json`, with the new step fields |
| (columns on `steps`) | Step | `ledger_input_tokens` and `ledger_output_tokens`, the gateway ledger totals of a gateway-routed job, copied onto the step row when the run ends |
| `samples` | 15-second host sample, and one per `sfct-*` scope | The host sampler |
| `rollups` | Hour of samples | Folded from `samples` |
| `workspace_events` | Guard denial | `workspace-events.json` |

The gateway ledger stays where it is and keeps its own table.
The wrapper reads the ledger over the gateway's existing API (extended below) and never opens its file, so the two services stay separate.

Why this and not the alternatives.

| Option | Saves | Costs |
| ------ | ----- | ----- |
| `metrics.db` in the wrapper, rebuilt from `run.json` and the ledger (recommended) | No new service. Worth a rebuild command: `run.json` is the record, the database is an index. | Resource samples are not rebuildable, so they have their own retention. |
| Only read `run.json` files from the artifact store on each request | Nothing new to store | A full scan per request, and no home for samples. Fine under a few hundred runs. |
| Prometheus and Grafana | Ready-made charts and alerts | A new service, a second UI that is not the web app, and per-run joins are awkward. Revisit when a team of people shares one engine. |
| Temporal visibility and search attributes | Already running | Holds neither samples nor per-step detail, and ties history to Temporal's own retention. |

## How long metrics are kept

The captain answered round 2 question 2: keep 30 days, make it configurable, and take monthly snapshots so history survives the short window.

| Data | Kept | Why |
| ---- | ---- | --- |
| `run.json` and run artifacts | Unchanged: they are the record and the evidence | The metrics database can be rebuilt from them |
| `runs`, `steps`, `workspace_events` | `SFCT_METRICS_RETENTION_DAYS`, default 30 | The captain's answer |
| Raw host samples | The smaller of that setting and 14 days | The largest table, needed only to explain a recent spike |
| Hourly rollups | `SFCT_METRICS_RETENTION_DAYS` | Same window as the run rows |
| Gateway ledger `calls` | `SFCT_METRICS_RETENTION_DAYS`, deleted by the gateway | The ledger has no clean-up today and grows with every call |
| Monthly snapshot | Kept until a person deletes it | See below |

Pruning runs once a day inside the wrapper and writes a count of deleted rows to its log.
Deleting `metrics.db` loses samples and rollups, and the ledger totals of runs whose jobs ended before the window, and a rebuild restores the rest from `run.json`.
A run open longer than the window (gates have no timeout, and a failed run stays open) can lose its early ledger rows before the run-end copy, so the ledger check skips jobs that started before the window.

### Monthly snapshots

On the first day of each month the wrapper writes `metrics-snapshot-<YYYY-MM>.json` and a short markdown report of the month that just ended: the headline numbers of the four groups, the top failure reasons by step and cost per merged PR.
The snapshot is written before that day's prune, and the prune keeps every row and rollup of the month just ended until its snapshot exists. Otherwise a 30-day window would delete the first day of a 31-day month before it was read. Once snapshots run, at the default this keeps rows at most one day past 30. Until story 9 ships them, the prune uses the setting alone.
A snapshot holds aggregates only, so it is small and outlives the 30-day rows. Snapshots live in a fixed folder on the wrapper's data volume and are not pruned.
The self-improvement side links the latest one through `GET /metrics/snapshots/latest`, below.
Snapshots are a goal rather than part of the first builds: story 9 delivers them.

## The API both sides read

The wrapper (`python/ticket_agent/api.py`) already serves `/runs`, `/runs/active` and `/rate` behind the engine key.
This adds read-only endpoints beside them.
The web app never calls the wrapper directly: it calls n8n `api-*` webhooks, as `api-rate` does for `/rate`. One new workflow, `workflows/api-metrics.json`, answers two fixed webhook paths with query parameters, as every `api-*` workflow does: `GET /webhook/metrics?group=<summary|resources|flow|cost|workspace|snapshot>&window=&by=` for the five group endpoints and `GET /webhook/run-metrics?id=<run_id>` for one run. It forwards them to the paths below, and the web app's `web/src/lib/api.ts` reads the webhook paths.
Both sides of the web app use the same ones, so a number cannot differ between them.

| Endpoint | Returns | Read by |
| -------- | ------- | ------- |
| `GET /metrics/summary?window=24h` | One object with the headline numbers of all four groups, each with its value, unit, window and the source it came from | Both sides' top rows |
| `GET /metrics/resources?window=1h&by=run` | Host series, factory series, and per-run series when `by=run`; the sampling method per point | Operations side |
| `GET /metrics/flow?window=7d` | Runs in flight, step time percentiles by step, gate waits, rework counts, first-pass rate, CI fix attempts | Both sides |
| `GET /metrics/cost?window=30d&by=step` | Tokens and cost per run, per step or per merged PR, with the ledger check | Both sides |
| `GET /metrics/workspace?window=30d` | Use by pipeline (agent and skill when they have a source), denials by rule, preflight failures, failure reasons by step | Self-improvement side |
| `GET /metrics/snapshots/latest` | The latest monthly snapshot's report and JSON. Webhook: `/webhook/metrics?group=snapshot` | Self-improvement side |
| `GET /runs/{run_id}/metrics` | One run: its steps with cost, time and tokens, its gate waits, its resource peak, its ledger total | The run page |

Rules every endpoint follows.

- `window` is one of `1h`, `24h`, `7d`, `30d`, `90d`. An unknown value is a 422 that lists the allowed ones.
- Each value carries `source` (`step_rows`, `run_json`, `ledger`, `sampler`, `workspace_events`) and `partial: true` when part of the window has no data, such as before a field existed, so a gap is shown as a gap and never as zero.
- Money is `cost_usd` as a number rounded to 6 places, as in the run view. Time is milliseconds. Shares are 0 to 1.
- Data about the lab host is served from the sampler's last report, and a host that has not reported answers `sampler: "offline"`, which the screens show.

The gateway gains one read endpoint, `GET /usage/calls?since=<ts>` behind the same key, returning rows in pages, so the wrapper can copy ledger totals onto the step rows and run the ledger check without reading the gateway's file.

## What the screens show

The Factory UX operations and self-improvement designs own the layout.
The drawings on the design card show where each number appears, on sample data shaped like the mock stack's runs.
The mock stack seeds tickets (`seeds/tickets.json`), not finished runs, so the screens need the build stories' seeding step to show a populated page, listed below.

| Screen | Numbers it reads, in the order the captain chose in round 2 question 1: flow and cost first |
| ------ | ------------------------------------------------------------------- |
| Operations: resources strip | Laid out in [ops-ui.md](ops-ui.md#the-resources-and-flow-view) |
| Operations: board and run list | Per run: state, current step, cost so far; the time in column comes from `step_started_at`, added to the run summary in [ops-ui.md](ops-ui.md#decisions-after-review) |
| Operations: run page | The run's steps with time and cost, gate waits, resource peak |
| Self-improvement: overview | First-pass success, rework loops, guard denials, preflight failures |
| Self-improvement: workspace use | Pipelines by use (agents and skills wait for a source), failure reasons by step, cost per merged PR |

## Round 2 questions

The captain answered all three: flow and cost first, 30 days with monthly snapshots, and the Claude share against other use read from the host's logs.

1. **Which numbers come first?**
   Answered: first the flow and cost headline (runs in flight, first-pass success, cost per merged PR), then resources.
   Flow and cost are already recorded, so they work after the first build story, while resources need the dispatch tags.
   The alternative puts resources first, which matches the Infinitary dashboard and waits for the sampler.
2. **How long are metrics kept?**
   Answered: 30 days, configurable by `SFCT_METRICS_RETENTION_DAYS`, with monthly snapshots as a goal (see "How long metrics are kept").
3. **What is the Claude share measured against?**
   The plan asked for the factory's share of Claude usage against other use. The gateway cannot give it, because subscription runs bypass it.
   Answered, (b): read other Claude Code token counts from the lab host's local session logs, so the share is the factory's tokens over all Claude Code tokens on that host. It gives the real share and depends on a log format Claude Code does not promise.
   (c) Show the factory's usage with no share. It is always correct and does not say how much of the allowance the factory takes.

## Build stories

Each is one pull request and works alone, in this order.

1. **Record the missing fields.** Step `cost_usd`, `started_at`, `last_error` and `detail` in `run.json`. Proof: a mock-stack run's `run.json` holds them.
2. **Metrics database and flow and cost endpoints.** `metrics.db`, the writer, the rebuild command, `/metrics/flow`, `/metrics/cost`, `/runs/{run_id}/metrics` and `/metrics/summary` for those two groups, the `ledger_input_tokens` and `ledger_output_tokens` step columns, the wrapper data volume, and the n8n webhook for them. Proof: the endpoints answer on the mock stack after a run.
3. **Dispatch tags.** Session, scope, worktree and branch names from the job id and a per-attempt suffix, with a test that each name parses back to its run id and that two attempts of one job get different names. Proof: a mock-stack job's names, and a harness unit test.
4. **Host sampler and resource endpoint.** Sampler, `samples` and `rollups`, `/metrics/resources`, the sampling method on each point, the Claude share (a reader of the host's local Claude Code session logs for token counts only, marked `partial` when unreadable), and the webhook path for it. Proof: a sampled run's scope shows under its run id.
5. **Gateway calls endpoint, ledger check and clean-up.** `GET /usage/calls`, the delete after `SFCT_METRICS_RETENTION_DAYS` (passed in the inference-gateway service's environment list in `stacks/ticket-agent/compose.yaml`, as `SFCT_INFERENCE_TPM_LIMIT` is, and described in `docs/guides/dev-env-setup.md` beside the gateway settings), the widened `step` column, the ledger check on gateway-routed jobs that started inside the window. Proof: a unit test of the delete and the endpoint on the mock stack.
6. **Workspace events.** The workflow adds each harness job's denials by an activity after the job, which writes `workspace-events.json` from the worker, with its name in `artifacts.py` and its row in `sdlc/artifacts.md`, stores it, and serves `/metrics/workspace` and its webhook. Proof: a seeded denial shows in the endpoint.
7. **Seed runs for the mock stack.** A script that starts a fixed set of runs on the mock stack so the screens have data. Proof: the run list on the mock stack shows them.
8. **Pruning.** The daily prune of metrics rows by `SFCT_METRICS_RETENTION_DAYS`, its log line, and the same setting in the wrapper service's environment list in `compose.yaml` (story 5 adds it to the gateway's first). The prune uses the setting alone until story 9 adds snapshots. Proof: a unit test with rows past their window.
9. **Monthly snapshots.** The first-of-month JSON snapshot and markdown report, written before that day's prune, with the prune changed to keep the month just ended until its snapshot exists, kept in a fixed folder on the wrapper's data volume, and `GET /metrics/snapshots/latest` with its `group=snapshot` webhook for the self-improvement side to link. Proof: a unit test with a month of rows, one with the first of a 31-day month showing no row is pruned before its snapshot, and the report on the mock stack.

The operations and self-improvement designs file the screens that read these endpoints.

## Risks

- A transient scope needs a user service manager on the lab host. The fallback is the process-group root, and the sampler names the method.
- `run.json` is written when a run ends, so a run that crashes before that has live numbers only. The wrapper backfills `runs` from the live view at each state change.
- The Claude share reads other Claude Code use from local session logs, whose format Claude Code does not promise. The sampler marks the share `partial` when it cannot read them. The captain accepted that in round 2 question 3, and the screens show Claude usage alone while the share is `partial`.

## References

- [direction.md](direction.md): the metrics part and the epic.
- [evidence-scoring.md](evidence-scoring.md) and [per-run-token.md](per-run-token.md): how a run's token and the gateway fit together.
- [sdlc/artifacts.md](sdlc/artifacts.md): the artifact names and their writers.
- [run-takeover.md](run-takeover.md): the `hc` session and worktree lifecycle that the tags apply to.
