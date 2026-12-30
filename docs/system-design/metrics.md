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
- The inference gateway keeps one ledger row per model call, keyed by run and job, and answers one run's token total.
- Nothing records how much of the computer the factory uses, because the `hc` session name, the worktree and the process tree carry no run id that a monitor can filter on.
- Nothing stores guard denials, preflight failures or why a step failed, so the self-improvement side has nothing to learn from.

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
| `StepRow` in `python/ticket_agent/models.py` | `step`, `iteration`, `status`, `attempts`, `started_at`, `duration_ms`, `tokens`, `cost_usd`, `last_error`, `feedback`, `detail` (`model`, `input_tokens`, `output_tokens`; for a harness job `job_id`, `turns`, `tool_calls`) and `answers` | It lives in workflow state. The time a run waits at a gate is not a row. |
| `run.json`, written by the `record_run` activity when a run ends or fails | outcome, ticket, owner, pipeline, per step `step`, `iteration`, `status`, `attempts`, `duration_ms`, `tokens`; `rounds`, `spec_revisions`, `investigation_reworks`, `decision_answers`, `recommendation_overrides`, `gate_actions` (`action`, `by`, `at`), `tokens`, `cost_usd`, `error` | Per step `cost_usd`, `started_at`, `last_error` and `detail`. When a gate opened, so only the time it was acted on is known. |
| The gateway ledger, `calls` table in `python/inference_gateway/ledger.py` | per model call `ts`, `run_id`, `job_id`, `step` (`plan` or `implement`), `model`, `input_tokens`, `output_tokens`, `status`, `estimated`; `GET /runs/{run_id}/usage` returns one run's or job's totals | No cost, no cache tokens, no list of calls over the API, and no clean-up of old rows. |
| The harness, `python/agent_runner/harness/hc_dispatch.py` | One `hc` session and one git worktree per job, under `~/.lab/worktrees` on the lab host | The session is named `j` plus 12 random hex characters, so nothing ties it to a run. |

Two facts the design leans on.
The job id is already `<run_id>-<step>-<n>`, so the gateway ledger can already be summed by run (`workflows.py` builds it for every step). The ledger's `step` column reads only `plan` and `implement` off that id, so the ledger story widens it to every step name.
The workflow already records step cost in `StepRow.cost_usd`, from `python/ticket_agent/budget.py` list prices, so cost does not need a second price table.

## The dispatch pattern: one run id on everything a run causes

The wrapper sets the run id when it starts a run.
The same id is stamped on each thing the run starts, so any of them points back to the run, and a monitor can sum by it.

| What | Today | Tag |
| ---- | ----- | --- |
| `hc` session name | `j` + random hex | `sfct-<run_id>-<step>-<n>`, which is the job id with a prefix. A step retry gets the next `n`. |
| Process scope | none | The session command is wrapped in a transient scope named `sfct-<run_id>-<step>-<n>.scope`, one scope per job, so its CPU and memory are the scope's own counters, and one run is the scopes matching `sfct-<run_id>-*`. |
| Worktree | `~/.lab/worktrees/<random>` | `~/.lab/worktrees/<run_id>/<step>-<n>`, so one folder per run under the one factory folder, and `du` or a monitor's working-folder match sums a run. |
| Branch in the template repo | `run/<random>` | `run/<run_id>-<step>-<n>` |
| Claude usage | The per-run token routes through the gateway at `/run/{run_id}/v1/messages`, so rows already carry run and job | Unchanged. The job id format is the contract, and it gets a test. |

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
| Claude usage | Tokens and requests through the gateway in the window, from `calls` | L |
| Claude share | Gateway tokens in the window divided by the configured token cap of the window. Other use of the same Claude account is not visible to the gateway, so the share is the factory's part of its own allowance, and the page says so. | L plus the existing rate setting |

### 2. Flow

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Runs in flight | Runs whose state is not `COMPLETED`, `FAILED` or `CANCELLED`, split into running and waiting at a gate | live run view |
| Time per step | `duration_ms` per step name, as median and 90th percentile over a window | S, R |
| Waits at gates | Time from a gate opening to its action. The gate open time is new: the workflow records `gate_opened_at` beside each `gate_actions` entry, which holds only the action time today. | R, new |
| Rework loops | `spec_revisions + investigation_reworks + rounds` and the count of step rows with `iteration > 1`, per run | R, S |
| First-pass success | Share of ended runs with outcome `COMPLETED` and zero rework loops and no step with `attempts > 1` | R |
| CI fix attempts | Count of `watch_ci` rows with `iteration > 1` per run | S, R |

### 3. Cost

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Tokens and cost per run | `tokens` and `cost_usd` of the run | R |
| Per step | The same per step row. Step `cost_usd` is not in `run.json` today and is new there. | S, R new |
| Per merged PR | Cost of a run whose outcome is `COMPLETED` and whose merge request was merged, plus the cost of earlier failed or cancelled runs of the same ticket. The run ends at the merge request review gate today, so the merged state needs the code host's answer, which the story that adds this metric reads. | R, new link |
| Ledger check | The ledger's total for the run beside `run.json` tokens. A gap above 5 percent is shown as a warning, and an `estimated` call is marked estimated. | L, R |

### 4. Workspace

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Agent, skill and pipeline use | Count of jobs per agent name, per skill invoked and per pipeline id, from the run record and the session's trace | R, W new |
| Guard denials | Tool calls the workspace's hooks or the allow list refused, by rule | W, new |
| Preflight failures | `.claude/preflight.sh` non-zero exits, with the failing check's name | W, new |
| Failure reasons by step | Count of failed step rows by step and by the error kind in `last_error` (`timeout`, `harness_error`, a validation error and so on) | S, R new |

W events come from the runner, which already reads the session's event stream for the trace (`python/agent_runner/trace.py`).
It writes one small `workspace-events.json` artifact per job, named by the existing artifact rules with the runner as writer, and `run.json` references it.
Denials and skill use are read from the trace's tool results and hook output, so a lab with no hooks reports zero, not an error.

## Where metrics are stored

Recommendation: one SQLite file in the wrapper's state, `metrics.db`, beside the run artifacts volume, written by the wrapper and rebuildable.

| Table | One row per | Filled from |
| ----- | ----------- | ----------- |
| `runs` | Run | `run.json` when it is written, plus the live view while the run is in flight |
| `steps` | Step row | `run.json`, with the new step fields |
| `gates` | Gate opened | `gate_opened_at`, `gate_actions` |
| `samples` | 15-second host sample, and one per `sfct-*` scope | The host sampler |
| `rollups` | Hour of samples | Folded from `samples` |
| `workspace_events` | Denial, preflight failure or skill use | `workspace-events.json` |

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

Recommendation, which round 2 question 2 asks the captain to confirm.

| Data | Kept | Why |
| ---- | ---- | --- |
| `run.json` and run artifacts | Unchanged: they are the record and the evidence | The metrics database can be rebuilt from them |
| `runs`, `steps`, `gates`, `workspace_events` | 365 days | A year is enough to see a trend across releases, and rows are small |
| Raw host samples | 14 days | Needed to explain a recent spike, and the largest table |
| Hourly rollups | 180 days | Keeps the shape of use after raw samples are gone |
| Gateway ledger `calls` | 90 days, then deleted by the gateway | The ledger has no clean-up today and grows with every call |

Pruning runs once a day inside the wrapper and writes a count of deleted rows to its log.
Deleting `metrics.db` loses samples and rollups only, and a rebuild restores the rest.

## The API both sides read

The wrapper (`python/ticket_agent/api.py`) already serves `/runs`, `/runs/active` and `/rate` behind the engine key.
This adds read-only endpoints beside them.
Both sides of the web app use the same ones, so a number cannot differ between them.

| Endpoint | Returns | Read by |
| -------- | ------- | ------- |
| `GET /metrics/summary?window=24h` | One object with the headline numbers of all four groups, each with its value, unit, window and the source it came from | Both sides' top rows |
| `GET /metrics/resources?window=1h&by=run` | Host series, factory series, and per-run series when `by=run`; the sampling method per point | Operations side |
| `GET /metrics/flow?window=7d` | Runs in flight, step time percentiles by step, gate waits, rework counts, first-pass rate, CI fix attempts | Both sides |
| `GET /metrics/cost?window=30d&by=step` | Tokens and cost per run, per step or per merged PR, with the ledger check | Both sides |
| `GET /metrics/workspace?window=30d` | Use by agent, skill and pipeline, denials by rule, preflight failures, failure reasons by step | Self-improvement side |
| `GET /runs/{run_id}/metrics` | One run: its steps with cost, time and tokens, its gate waits, its resource peak, its ledger total | The run page |

Rules every endpoint follows.

- `window` is one of `1h`, `24h`, `7d`, `30d`, `90d`. An unknown value is a 422 that lists the allowed ones.
- Each value carries `source` (`step_rows`, `run_json`, `ledger`, `sampler`, `workspace_events`) and `partial: true` when part of the window has no data, such as before a field existed, so a gap is shown as a gap and never as zero.
- Money is `cost_usd` as a number rounded to 6 places, as in the run view. Time is milliseconds. Shares are 0 to 1.
- Data about the lab host is served from the sampler's last report, and a host that has not reported answers `sampler: "offline"`, which the screens show.

The gateway gains one read endpoint, `GET /usage/calls?since=<ts>` behind the same key, returning rows in pages, so the wrapper can fill and check its tables without reading the gateway's file.

## What the screens show

The Factory UX operations and self-improvement designs own the layout.
The drawings on the design card show where each number appears, on sample data shaped like the mock stack's runs.
The mock stack seeds tickets (`seeds/tickets.json`), not finished runs, so the screens need the build stories' seeding step to show a populated page, listed below.

| Screen | Numbers it reads, in order of the round 2 question 1 recommendation |
| ------ | ------------------------------------------------------------------- |
| Operations: resources strip | Runs in flight, host CPU and memory with the factory's share, Claude tokens against the cap |
| Operations: board and run list | Per run: state, current step, wait at gate, cost so far |
| Operations: run page | The run's steps with time and cost, gate waits, resource peak |
| Self-improvement: overview | First-pass success, rework loops, guard denials, preflight failures |
| Self-improvement: workspace use | Agents, skills and pipelines by use, failure reasons by step, cost per merged PR |

## Round 2 questions

Each has a recommendation and a default.

1. **Which numbers come first?**
   Recommendation and default: first the flow and cost headline (runs in flight, first-pass success, cost per merged PR), then resources.
   Flow and cost are already recorded, so they work after the first build story, while resources need the dispatch tags.
   The alternative puts resources first, which matches the Infinitary dashboard and waits for the sampler.
2. **How long are metrics kept?**
   Recommendation and default: the table under "How long metrics are kept", with 365 days for run rows and 14 days for raw samples.
   A shorter window saves disk and loses year-on-year comparison. A longer one costs more disk for samples only.

## Build stories

Each is one pull request and works alone, in this order.

1. **Record the missing fields.** Step `cost_usd`, `started_at`, `last_error` and `detail` in `run.json`, and `gate_opened_at` beside each gate action. Proof: a mock-stack run's `run.json` holds them.
2. **Metrics database and flow and cost endpoints.** `metrics.db`, the writer, the rebuild command, `/metrics/flow`, `/metrics/cost`, `/runs/{run_id}/metrics` and `/metrics/summary` for those two groups. Proof: the endpoints answer on the mock stack after a run.
3. **Dispatch tags.** Session, scope, worktree and branch names from the run id, with a test that each name parses back to its run id. Proof: a mock-stack job's names, and a harness unit test.
4. **Host sampler and resource endpoint.** Sampler, `samples` and `rollups`, `/metrics/resources`, the sampling method on each point. Proof: a sampled run's scope shows under its run id.
5. **Gateway calls endpoint, ledger check and clean-up.** `GET /usage/calls`, the 90-day delete, the ledger check on cost. Proof: a unit test of the delete and the endpoint on the mock stack.
6. **Workspace events.** The runner writes `workspace-events.json`, the wrapper stores it, `/metrics/workspace`. Proof: a seeded denial shows in the endpoint.
7. **Seed runs for the mock stack.** A script that starts a fixed set of runs on the mock stack so the screens have data. Proof: the run list on the mock stack shows them.
8. **Pruning.** The daily prune of metrics rows and its log line. Proof: a unit test with rows past their window.

The operations and self-improvement designs file the screens that read these endpoints.

## Risks

- A transient scope needs a user service manager on the lab host. The fallback is the process-group root, and the sampler names the method.
- `run.json` is written when a run ends, so a run that crashes before that has live numbers only. The wrapper backfills `runs` from the live view at each state change.
- The Claude share is the factory's part of its own cap. If the captain wants the computer-wide Claude share, a later story needs the account's usage report.

## References

- [direction.md](direction.md): the metrics part and the epic.
- [evidence-scoring.md](evidence-scoring.md) and [per-run-token.md](per-run-token.md): how a run's token and the gateway fit together.
- [sdlc/artifacts.md](sdlc/artifacts.md): the artifact names and their writers.
- [run-takeover.md](run-takeover.md): the `hc` session and worktree lifecycle that the tags apply to.
