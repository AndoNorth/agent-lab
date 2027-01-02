---
status: draft
date: 2026-12-30
updated: 2026-12-31
issues: [182]
scope: [metrics, web, runner, gateway, workflow, workspace]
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
- No run records which project's AI workspace it ran in, so the loops a project's runs go through and the tools they use cannot be told apart from another project's.

Without one settled place and one API, each side builds its own reader and the two disagree.

## Goals

- Four metric groups, each metric defined by its source and its formula: resources, flow, cost and workspace.
- A dispatch pattern that tags everything a run causes with its run id, so the factory's work and resources filter from other use of the same computer.
- One place the metrics are stored, how long each kind is kept, and one API that both sides read.
- Loop and tool metrics per project AI workspace, each pointing at the workspace file or factory setting it suggests changing (see "Loops and tools per project workspace").
- Build stories that deliver this in small steps, each shippable alone.

## Non-Goals

- Alerting, paging or budgets that stop a run. The budget and the per-run allowance already exist and stay as built.
- Sign-in and per-person views. Who acted is the later shared-use epic.
- Tracing inside a model session. The full tool-call trace stays on the runner, fetched by job id.
- A metrics server such as Prometheus. The reasoning is under "Where metrics are stored".
- Suggestions, verdicts on whether a workspace change helped, and the screens that show them. They belong to the self-improvement design, which is deferred. This page measures and stops there.

## What exists today

| Source | What it holds | What it lacks |
| ------ | ------------- | ------------- |
| `StepRow` in `python/ticket_agent/models.py` | `step`, `iteration`, `status`, `attempts`, `started_at`, `duration_ms`, `tokens`, `cost_usd`, `last_error`, `feedback`, `detail` (`model`, `input_tokens`, `output_tokens`; for a harness job `job_id`, `turns`, `tool_calls`) and `answers` | It lives in workflow state, so it is gone once the workflow is old. Every gate is a row of its own (`approve_plan`, `review_mr`, `approve_investigation`, `approve_spec`, `answer`, `answer_decisions`), whose `started_at` is when the gate opened and `duration_ms` the wait. |
| `run.json`, written by the `record_run` activity when a run ends or fails | engine version, outcome, ticket, owner, pipeline, per step `step`, `iteration`, `status`, `attempts`, `duration_ms`, `tokens`; `rounds`, `spec_revisions`, `investigation_reworks`, `decision_answers`, `recommendation_overrides`, `gate_actions` (`action`, `by`, `at`), `tokens`, `cost_usd`, `error` | Per step `cost_usd`, `started_at`, `last_error` and `detail`. |
| The gateway ledger, `calls` table in `python/inference_gateway/ledger.py` | per model call `ts`, `run_id`, `job_id`, `step` (`plan` or `implement`), `model`, `input_tokens`, `output_tokens`, `status`, `estimated`; `GET /runs/{run_id}/usage` returns one run's or job's totals | No cost, no cache tokens, no list of calls over the API, and no clean-up of old rows. It holds only calls routed through the gateway: see below. |
| The harness, `python/agent_runner/harness/hc_dispatch.py` | One `hc` session and one git worktree per job, under `~/.lab/worktrees` on the lab host | Its session, scope, worktree and branch carry the run id (see "The dispatch pattern"). It starts `claude -p` with the subscription token and no `ANTHROPIC_BASE_URL` (`hc_dispatch.py`), so its model calls never reach the gateway. |

Two facts the design leans on.
The job id is already `<run_id>-<step>-<n>` (`workflows.py` builds it for every step), so ledger rows of gateway-routed jobs can be summed by run. A retried attempt reuses its job id, and the ledger's `step` column reads only `plan` and `implement` off it, so the ledger story widens that to every step name.
The `hc` harness, which runs the subscription runs, leaves no ledger rows at all. Claude usage per job therefore comes from the step rows (`tokens` and `detail`, which carry run, job, model and cache tokens), and the ledger is the source only for jobs routed through the gateway.
The workflow already records step cost in `StepRow.cost_usd`, from `python/ticket_agent/budget.py` list prices, so cost does not need a second price table.

## The dispatch pattern: one run id on everything a run causes

The wrapper sets the run id when it starts a run.
The same id is stamped on each thing the run starts, so any of them points back to the run, and a monitor can sum by it.

| What | Today | Tag |
| ---- | ----- | --- |
| `hc` session name | `j` + random hex | `sfct-<run_id hex suffix>-<step>-<n>-<attempt>`, cut to `hc`'s 32 characters (`hc run --name` takes 1 to 32 characters of `a-z 0-9 - _ .`), where the hex suffix is the last 8 characters of the run id, `<step>` is shortened when needed and `<attempt>` is 4 random hex characters per attempt. The scope, folder and branch below carry the whole job id `<run_id>-<step>-<n>`. A retried attempt reuses its job id, and a name that is only the job id would collide with what a lost or half-cleaned attempt left, so the suffix stays. |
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

Each metric below names its source: step rows (S), `run.json` (R), the gateway ledger (L), the host sampler (H), each job's `tool_use` map (T), or the workspace events (W). T and W are added by this design.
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
| First-pass success | Of the ended runs (`COMPLETED` or `CANCELLED`), the share with outcome `COMPLETED`, zero send-backs and no retried attempt. A row's `attempts` is above 1 only when every attempt failed, so a retry that succeeded counts from story 15's per-attempt record, and until then the share counts only failed retries. | R, story 15 |
| CI fix attempts | Count of `watch_ci` rows with `iteration > 1` per run | S, R |

### 3. Cost

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Tokens and cost per run | `tokens` and `cost_usd` of the run | R |
| Per step | The same per step row. Step `cost_usd` is not in `run.json` today and is new there. | S, R new |
| Per merged PR | Cost of a run whose outcome is `COMPLETED` and whose merge request was merged, plus the cost of earlier failed or cancelled runs of the same ticket. The run ends at the merge request review gate today, so the merged state needs the code host's answer, which the story that adds this metric reads. | R, new link |
| Ledger check | For gateway-routed jobs that started inside the retention window, the ledger's total beside the step rows' `detail` `input_tokens` plus `output_tokens`. `run.json` tokens also count cache tokens (a cache read as a tenth of a token), which the ledger does not, so they are not compared. A gap above 5 percent is a warning, and an `estimated` call is marked estimated. | L, S |

### 4. Workspace

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Agent, skill and pipeline use | Per pipeline id: count of runs, from `run.json`. Per agent and per skill: these wait. No run records an agent name today, because a pipeline step's `agent:` is parsed and never read, and `hc` sessions get no Skill tool, so a trace holds no skill call. Named agent use and skill calls are defined under "Loops and tools per project workspace": an agent by the steps that name it, a skill at zero until a session can invoke one. | R; agents and skills below |
| Guard denials | Tool calls the workspace's guard or the allow list refused, by rule, from the `refused` counts in each job's `tool_use` map, the one count of refusals. W adds example texts of each rule's refusals and counts none. | T, new; W for examples |
| Preflight failures | Failed `preflight` step rows, whose `last_error` carries the `FAIL` lines that name the failing checks | S, R new |
| Failure reasons by step | Count of failed step rows by step and by the error kind in `last_error` (`timeout`, `harness_error`, a validation error and so on) | S, R new |

Refusals are counted once, in the `tool_use` map that story 12 adds (see Tools under "Loops and tools per project workspace"). It counts on the session's event stream as entries arrive, so it sees every refusal, past the trace's 500-entry cap too.
W events are example refusals only: for each rule, the first three a job hit, each with the tool call's input and the refusal message, so a person reading a count sees what was refused. They come from the runner, which already reads the session's event stream for the trace (`python/agent_runner/trace.py`).
The runner keeps each job's trace for 24 hours only, so the workflow adds each harness job's examples with an activity right after that job, and the activity writes the run-level `workspace-events.json` as an engine artifact from the worker, which holds the artifact key as `record_run` does for `run.json`. Building it at run end would lose jobs older than 24 hours when a later gate waits with no timeout. The activity writes only when the job had refusals, because the store refuses a name's 21st version and a run with reworks and CI fixes can reach it. A refused write loses examples and no count. Like `record_run`, the write is best effort: a refused or failed write is logged and never changes the run's outcome. Artifact names have one writer from a fixed table, so story 6 adds the name to `python/agent_runner/artifacts.py` and its row to [sdlc/artifacts.md](sdlc/artifacts.md).
Examples are read from the trace's tool results and hook output, so a lab with no hooks has none, not an error.

## Loops and tools per project workspace

The next question after the four groups is narrower: for one project's AI workspace, which loops do its runs go through, which tools do they use, and what in that workspace or in the factory's operations would make the next runs better.
This section answers it with numbers and stops there. Turning the numbers into suggestions is the self-improvement design's job, and that design is deferred.

### What a project is

A run's project is the project layer its AI workspace was built from: `workspaces/<layer>/` laid over `workspace-template/` (see [glossary.md](../glossary.md)).
The layer is what a person upgrades, so it is the grouping. A layer can serve several run targets, so `target` is the second grouping.
A run's workspace build is its layer and the factory commit the layer was built from, written `<layer>@<sha12>`, so two versions of one project's workspace can be compared.

Story 10 is built: `scripts/build-workspace.sh` commits a `.workspace-build.json` at the copy's root, holding the layer, the source commit and the tool inventory below, so every sandbox cut from the copy holds it. Before it, the commit sat in an ignored `.deployed-from` and the layer only in the subject of the build commit.
With `SFCT_HC_WORKSPACE_SOURCE` set, the `hc` harness builds the workspace at each run's first job and pins the run's later jobs to the commit it cut that job's sandbox from (`hc_dispatch.py`, the pin under `sfct-runs/`), so a run keeps one build from its first job to its last.
The harness reads the file from each job's sandbox and returns it on the job result, and the workflow writes the first job's answer to `run.json` as `workspace`.
A pin is deleted 30 days after the run's first job (`PIN_KEEP_DAYS`), and a run still waiting at a gate after that gets a fresh build at its next job, so a step row's `detail` keeps its build only when it differs from the run's.
Runs with no AI workspace have project `none`, and every value that includes them carries `partial: true`. These are runs on the `claude_code` harness, which works in a clone of the target, and runs from before story 10. The mock stack's `fake` harness has no AI workspace either, so story 10 has it return a fixture build and mock-stack runs get a project. A ticket label `sim:build-<name>` picks the fixture build, as `sim:large` picks the fake harness's large job today, so seeded runs can cover two builds.

### Loops

A loop is work sent back to a step that already ran.
The step rows are in run order, and a row's `iteration` is the number of earlier rows of its step plus one (`_new_row` in `workflows.py`).
So a loop is counted at each row that runs a step again: a working step (`investigate`, `shape`, `plan`, `implement`) with `iteration > 1`, or any step right after its own failed row.
Its kind is named by the row just before it. Gate and `watch_ci` rows that repeat inside a loop belong to that loop and are not counted again.
One formula covers every kind, including a kind a new pipeline adds.

| Loop kind | Row before the rerun | Ceiling in the code | Cause kept | Points to |
| --------- | -------------------- | ------------------- | ---------- | --------- |
| Plan send-back | `approve_plan`, action `reject_plan` | none | The rerun row's `feedback` | The plan step's agent file and the repo card's context. Repeated send-backs: a pipeline with `investigate` or `shape` before `plan` |
| Merge request send-back | `review_mr`, action `request_changes` | none | The rerun row's `feedback` | The implement step's agent file, the target's `verify` commands, the repo card's conventions |
| Investigation rework | `approve_investigation`, action `request_changes` | `MAX_INVESTIGATION_REWORKS`, 3 | The rerun row's `feedback`, also kept in `feedback.json` | `.claude/agents/investigator.md` |
| Spec revision | `approve_spec`, action `request_changes` | `MAX_SPEC_REVISIONS`, 3 | The rerun `shape` row's `feedback`, also kept in `feedback.json` | `.claude/agents/shaper.md` |
| Question round | `answer` | `MAX_QUESTION_ROUNDS`, 2 per phase | The answers the rerun row adds to the row before it of the same step: a row's `answers` hold every answer of its phase so far, each question with its answer | The repo card and `AGENTS.append.md`: an answer given in two runs is a fact the workspace should hold |
| Decision round | `answer_decisions` | `MAX_DECISION_ROUNDS`, 3 | The run's `decisions.json` artifact and the answers `record_answers` stores. `recommendation_overrides` counts the answers that left the recommendation | The repo card, when a decision gets the same answer in two runs. `.claude/agents/shaper.md`, when answers often leave its recommendation |
| CI fix | `watch_ci` with CI failing | The run's `ci_fix_attempts`, 2 by default | The failing check names in the `watch_ci` row's `detail.checks` | That check in the target's `verify` list in the layer's `targets.yaml`, and in `.claude/platform-preflight.sh` when the check failed for a missing tool |
| Retry | Not a rerun row: an attempt of a row that failed and was tried again. A row's `attempts` is above 1 only when every attempt failed (`_note_attempts`), so story 15's per-attempt record is the source | The activity's retry policy | The error of each failed attempt, in story 15's record | Factory operations: the runner, the dispatch host and the code host connection a failed attempt hit. A failed session is not retried, so not the turn limit. Not the workspace |
| Budget or limit stop | The same step's failed row, whose `last_error` is `Stopped: budget exhausted` or `Stopped by the shared inference limit` | The run's token allowance | The stop reason | Factory operations: the run's allowance and the shared inference limit (`SFCT_INFERENCE_TPM_LIMIT`) |
| Restart | The same step's failed row with any other `last_error`, after the gate action `restart` | none | The failed row's `last_error` | Factory operations, by the failed step's error |

Each kind is measured per project, in the window, and grouped `by=kind`, `step`, `pipeline`, `build` or `target`:

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Loops per run | Rows counted as loops of the kind, divided by the ended runs. A retry counts each attempt past the first, from story 15's record. | S, R, story 15 for retries |
| Share of runs | Ended runs with at least one loop of the kind, divided by the ended runs. For send-backs this is the reference kit's `sent_back`. | S, R |
| Send-back rate per gate | For `approve_plan`, `approve_spec`, `approve_investigation` and `review_mr`: the gate's rows followed by a rerun of a working step, divided by all the gate's rows, so it shows which gate catches problems. The `reject_plan` and `request_changes` counts in `gate_actions` check the total. | S, R |
| Hours added | The rerun rows' `duration_ms`, plus the wait before each one, so a person's time in the loop shows: the gate row's `duration_ms` where a gate came before, and otherwise, for a stop or a restart, the time from the failed row's end to the rerun row's `started_at` | S, R new (story 1) |
| Cost added | The rerun rows' `cost_usd` | S, R new (story 1) |
| Tokens on retried attempts | Tokens of the attempts that failed before the attempt that returned, per step and per run, for sizing models. For a job the gateway counts, the row already holds them: `_settled` and `llm_plan` replace the job's usage with the ledger total for its job id, which every attempt shares. For any other job a row's `tokens` comes only from the attempt that returned (`_spend` in `workflows.py`), so those tokens are on no row today. | The ledger total for gateway-counted jobs; per-attempt token rows for the rest, new (story 15) |
| Ceiling hits | Runs where the kind reached its ceiling: for a CI fix a failed `watch_ci` row whose `last_error` says the fix attempts are spent, for a question round a phase whose `rounds` count equals `MAX_QUESTION_ROUNDS` | S, R new |
| Causes | The latest ten causes of the kind, newest first. Fixed names (check names, error kinds) are counted. Free text (feedback, questions) is listed and never grouped by a model. | S, R |
| Lead time per ticket | Per step, the visits per ticket (the step's rows across the ticket's runs, return trips counted) times the mean hours per visit. The products add up to the time the ticket's rows took, and the largest names the step that takes the time. | S, R new (story 1) |
| Time and tokens per run | Medians over `COMPLETED` runs only, so failed runs do not pull them down, as the kit's `run_minutes` and `run_tokens` do. Time runs from the first row's `started_at` to the end of the last row, and tokens are the run's `tokens`. | R new (story 1) |

`run.json` holds the step rows in order today, so every kind can be counted from it. It also holds each step row's `feedback` and `answers`, which are the causes (story 11).

### Tools

| Metric | Formula | Source |
| ------ | ------- | ------ |
| Tool calls by tool | Per job, the `tool_call` entries by `tool`, with the number whose result was an error. Summed per step, run, project and build. | The runner's trace sink, new counter |
| Allow-list refusals | Calls the session's permission settings refused, by tool, and for Bash by the command's first word | The `permission_denials` list on the session's `result` line, which Claude Code prints and the adapters do not read today. New |
| Guard refusals | Bash calls the workspace guard blocked, by matched pattern, from tool results carrying the guard's `Matched pattern:` line (`.claude/hooks/deny-dangerous.sh`) | The trace's tool results, new. Story 6 keeps example refusals as workspace events and counts none |
| Guard flags | A refusal rule flagged for review when it fires more than 10 times in 14 days, or 3 times or more in one run, a run fighting the rule. A flag is a question for a person, never proof that the rule is wrong. | From the `refused` counts in `tool_use`, with the reference kit's thresholds |
| Named agent use | Per agent, the steps whose pipeline step names it with `agent:`, with their loops, failures and cost. It counts named, not loaded: a session does not load the agent file today. | The run's pipeline, from the copy of `SFCT_PIPELINES_DIR` that the wrapper loads when it starts, written on each step row by story 10. New |
| Skill calls | `Skill` calls by skill name. Zero while sessions have no Skill tool: an `hc` session that may write gets `Read,Glob,Grep,Edit,Write`, and Bash only when `SFCT_HC_BASH` is `1`. | The trace, new. Waits for a session that can invoke a skill |
| Subagent calls | Calls of Claude Code's subagent tool by agent type. Zero while sessions have no such tool. | The trace, new. Waits |
| Script runs | Bash calls whose command runs a workspace file (`.claude/*.sh`) or one of the target's `verify` commands, by script, with how many failed. `.claude/preflight.sh` runs as a SessionStart hook and as the `preflight` step, never as a Bash call, so its pass and fail come from the `preflight` step row. | The trace, new, and S |
| Inventory against use | Each tool the build holds, beside its use in the window: agents, skills, hook scripts, the guard's pattern count, scripts, pipelines with the agents they name, and the target's `verify` commands. A tool with no use in 30 days is listed as unused. The pipelines runs use come from the wrapper's loaded copy, which lags a build that changes `pipelines/` until the wrapper restarts, so a step's `agent:` can differ from the pipelines in its run's inventory. | `.workspace-build.json`, new |

The trace stores at most 500 entries a job (`MAX_ENTRIES` in `trace.py`), and the runner keeps a job for 24 hours by default (`SFCT_JOB_RETENTION_S`), so tool use is counted as entries arrive, not read back later.
`TraceSink` already counts every `tool_call`, past the cap too, and `JobResult.tool_calls` carries the total.
Story 12 widens that counter into one map per job, returned on the job result as `tool_use` and kept in the step row's `detail`, so with story 1 it reaches `run.json` and outlives the trace.
Both harnesses read the session's events through the same `_Stream` class in `claude_code.py`, so the count is made in one place.

```json
{"calls": {"Read": 41, "Edit": 6, "Bash": 12}, "errors": {"Bash": 2},
 "refused": {"allow:Bash(npm)": 2, "guard:rm -rf": 1},
 "skills": {}, "agents": {}, "scripts": {"verify:cd python && uv run --frozen pytest": 1}}
```

Each map keeps its 50 largest keys and sums the rest under `other`, so a long session cannot grow the record.

What each tool number points to:

| Finding | Points to |
| ------- | --------- |
| An allow-list refusal of a command the project needs | An allow entry in the layer's `settings.add.json` |
| An allow-list refusal of a command the project does not need | A note in the step's agent file |
| A guard rule that is right but keeps firing | The step's agent file, or the repo card's `Never` section |
| A project rule that is wrong | The layer's `.claude/hooks/local-patterns.txt`. The template's `dangerous-patterns.txt` changes only through a reviewed template change |
| An unused skill or agent | Make it reachable, through the Skill tool or a step whose `agent:` loads, or remove it from the layer |
| Errors of one tool, or a script that often fails | The script, or a tool missing from the workspace's dev shell, which `.claude/platform-preflight.sh` should check |
| A `verify` command no session runs | The implement step's agent file |

### Comparing two builds of one project's workspace

Every loop and tool value can be grouped `by=build`, so a workspace change shows as the new build's numbers beside the previous build's.
A side with fewer than 8 ended runs answers `too_few: true` and no difference, the reference kit's minimum.
The answer names the project's other builds inside the compared days, because the numbers cannot tell them apart.
It gives numbers, never a verdict: judging a change belongs to the deferred self-improvement design.

### What the reference kits measure, and what this page takes

The reference software factory kits keep a small set of task-execution metrics.
The newest kit adds a learning loop (`improve.py`, `flow_model.py`) and a guard report to the older kit's statistics (`stats.py`).

| Kit metric | What the kit computes | Here |
| ---------- | --------------------- | ---- |
| `sent_back` | Share of implement tasks a failed job sent back | Adopted as the share of runs, per loop kind |
| `run_ok` | Share of runs that succeeded | Already here as first-pass success, which is stricter: no send-back and, once story 15 records every attempt, no retry |
| `lead_hours` | Hours from an item's first move to its merge | Adapted as lead time per ticket, hours times visits per step, which the flow model also uses |
| `run_minutes`, `run_tokens` | Minutes and tokens of successful runs only | Adopted: time and tokens per run count `COMPLETED` runs only |
| A registered change and its verdict | A change names its metric and direction first, and the same number of days on each side is compared, with at least 8 pieces of work a side and the other changes in those days named | Adapted: the comparison of two builds keeps the 8-run minimum and names the other builds, and gives no verdict while the self-improvement design is deferred |
| Guard report | Refusals grouped by rule, flagged above 10 in 14 days or at 3 in one session | Adopted as guard flags, for the guard and the allow list both, with 3 in one run |
| `better` and `unit` on every metric | Each metric says whether up or down is better, and its unit | Adopted for every endpoint, so one before-and-after rule reads every number |
| Flow model `show` | Hours per item at each station, and how often work moves back | Adapted: the loop kinds are its moves back, with the hours and cost each adds |
| Flow model `choose` | Scores proposed changes by resampling the history 300 times | Left out: scoring a proposed change is suggestion work, which is deferred |
| Per-step runs, successes, failures, cost and hours | Totals per step | Already here, as time per step, failure reasons by step and cost per step |
| Usage attribution | The factory's, chat seats' and interactive use's share of the weekly allowance | Already here, as the Claude share |
| Stall age | Time since a running job's last tool progress | Left out: a live signal of a running job, which the operations design owns |
| Story points, velocity, burn-down, cost per point, seat dollars | Tracker points and subscription-equivalent dollars | Left out: the factory reads no story points, and cost per merged PR answers the cost question |
| `learning.metrics_cmd` | A command through which a project adds its own metrics | Left out for now: one project layer exists. Revisit when a second project needs a metric of its own |

### Decisions this section makes

- A project is its project layer, not its target, because the layer is what gets upgraded. Grouping by target stays available as `by=target`.
- Tool use is counted on the job result as the session runs, because the trace keeps 500 entries and 24 hours.
- Refusals are counted once, in `tool_use`, which every endpoint reads. Workspace events keep example texts and count nothing, so two endpoints cannot disagree on a refusal count.
- Loops are reruns named by the row before them, so a new loop kind needs no new metric.
- Builds are compared with numbers and no verdict, and causes are listed, counted only where they are fixed names. No model call groups free text, as in the kit's learning loop.

## Where metrics are stored

Recommendation: one SQLite file, `metrics.db`, written by the wrapper. The wrapper has no writable volume today (its compose service mounts only read-only seeds and pipelines, and the artifacts volume is the runner's), so story 2 adds a wrapper data volume.

Built with story 2: the wrapper keeps `metrics.db` at `SFCT_METRICS_DB_PATH` on its `wrapper_data` volume (`python/ticket_agent/metrics.py`).
The worker asks the wrapper to index a run each time it writes the run's `run.json` or `workspace-events.json`, and the wrapper reads both from the runner, so a lost request is caught up by the next one or by a rebuild.
Built with story 13: the `runs` table gains `project` (the layer, or `none`), `workspace_build` and `target`, the `steps` table gains `workspace_build`, `agent`, `loop_kind`, `feedback`, `answers`, `cause`, `retry_tokens` and `retry_errors`, and the `tool_use` and `workspace_builds` tables are filled when a run is indexed (`python/ticket_agent/loop_kinds.py` names the kind a row starts, `loop_metrics.py` reads them).
`cause` holds the fixed names that are counted (a CI fix's failing checks, a stop's or a restart's error kind), so free text is never grouped. The schema version is 3, so an older file is dropped and refilled from `run.json`. The workflow now writes the run's target id to `run.json`, so a run from before it has no target.
`/metrics/projects`, `/metrics/loops`, `/metrics/tools` and their `group=` webhooks take `project` as the doc below says. Durations are milliseconds, as the rules require, so the loop metrics answer `time_added_ms`, `ms_per_ticket` and `run_ms` where this page says hours. Built with story 15: the agent runner keeps each lost attempt of a job id (its last reported tokens and why it ended) and the result of the attempt that returns carries them as `attempts_usage`. The workflow writes them on the step row's `detail`, a row that returned after a lost attempt counts the extra attempts in `attempts`, and `retry_tokens` holds the tokens of the attempts the gateway did not count. A run recorded before story 15 has no such attempts.
Built with story 4: `samples` (one host row and one row per scope per report, keyed by time and scope), `rollups` (one row per hour and scope, refolded each time a report lands) and `claude_other` (the other Claude Code tokens by hour) are created beside the run tables but kept out of the schema reset and the rebuild, because samples cannot be rebuilt from `run.json`. The sampler (`python/ticket_agent/sampler.py`) runs on the lab host, outside the wrapper's container, and posts a report to `POST /metrics/samples` every 15 seconds; `/metrics/resources` and the webhook group `group=resources` read them. A window of 1h or 24h reads raw samples (15-second and 5-minute points) and a longer one reads the hourly rollups. A host that has not reported for 60 seconds answers `sampler: "offline"`.
`GET /runs/{run_id}/metrics` (issue #293) fills `resource_peak` and `sampler` from the same stored samples, for a run in flight and an ended one: `resource_peak` is `null` when no sample names the run, otherwise `{cpu_pct, mem_bytes, methods}` with the two numbers as metrics, built as `by=run` builds `runs[].peak` (each scope's maximum in a 15-second slot, summed across the run's scopes, then the highest slot), so the two answers agree for `window=1h`; a longer window uses coarser slots and can answer higher. Hours whose raw samples were pruned come from the rollups, at hourly slots. A run in flight is `partial` while the sampler is offline; an ended run's peak is never marked `partial`, even when the sampler missed part of its span.
The sampler follows the `sfct-*.scope` cgroups where the harness makes them (story 3) and otherwise the processes working under the factory's worktree folder, and each point names its method (`scope` or `workdir`). It does not yet follow a process tree from a recorded root pid, because no job record holds one. Its CPU is a percent of the whole computer. The factory's CPU and memory share is the scopes' sum over the host's reading, from 0 to 1. The Claude share is the step rows' tokens whose model is a Claude model over those plus the other tokens read from `~/.claude/projects`, outside the factory's worktrees, counted once per message id and grouped by hour, so a window starts at the hour its first minute falls in.
A new or outdated file is filled from every `run.json` in the artifact store when the wrapper starts, and `python -m ticket_agent.metrics rebuild` does the same by hand.
A step's failure is counted under a fixed error kind matched on its `last_error`, such as `timeout`, `budget` or `git`, and `other` when none matches.
Story 6's examples are written by the activity that ran the job, once the job ends, and taken off its result first, so a refused command's text never enters the workflow's history.

| Table | One row per | Filled from |
| ----- | ----------- | ----------- |
| `runs` | Run | `run.json` when it is written, plus the live view while the run is in flight |
| `steps` | Step row | `run.json`, with the new step fields |
| (columns on `steps`) | Step | `ledger_input_tokens` and `ledger_output_tokens`, the gateway ledger totals of a gateway-routed job, copied onto the step row when the run ends |
| `samples` | 15-second host sample, and one per `sfct-*` scope | The host sampler |
| `rollups` | Hour of samples | Folded from `samples` |
| `workspace_events` | Example refusal: its rule, job, tool call input and message | `workspace-events.json` |
| (columns on `runs`) | Run | `project`, `workspace_build` and `target`, from `run.json` `workspace` and `target` |
| (columns on `steps`) | Step | `workspace_build`, `agent`, `loop_kind` (the kind named by the row before, worked out when the row is written), `feedback` and `answers` |
| `tool_use` | Job and key | The step row's `detail.tool_use`: the map (`calls`, `errors`, `refused`, `skills`, `agents`, `scripts`), the key and its count |
| `workspace_builds` | Workspace build | `run.json` `workspace`: layer, source commit, first and last run seen, and the inventory |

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
| `runs`, `steps`, `workspace_events`, `tool_use` | `SFCT_METRICS_RETENTION_DAYS`, default 30 | The captain's answer |
| `workspace_builds` | While a run row names the build, and always the newest build of each project | Small, and the inventory is what "unused" is read against |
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
A snapshot holds aggregates only, so it is small and outlives the 30-day rows. Snapshots live in `snapshots/` beside `metrics.db` on the wrapper's data volume and are not pruned. Each holds the month's flow, cost (including cost per merged PR), workspace and resource headlines, the top five failure reasons by step, and each project's loops and tools report.
The self-improvement side links the latest one through `GET /metrics/snapshots/latest`, below.
Snapshots are a goal rather than part of the first builds: story 9 delivers them.

## The API both sides read

The wrapper (`python/ticket_agent/api.py`) already serves `/runs`, `/runs/active` and `/rate` behind the engine key.
This adds read-only endpoints beside them.
The web app never calls the wrapper directly: it calls n8n `api-*` webhooks, as `api-rate` does for `/rate`. One new workflow, `workflows/api-metrics.json`, answers two fixed webhook paths with query parameters, as every `api-*` workflow does: `GET /webhook/metrics?group=<summary|resources|flow|cost|workspace|snapshot>&window=&by=` for the five group endpoints and `GET /webhook/run-metrics?id=<run_id>` for one run. It forwards them to the paths below, and the web app's `web/src/lib/api.ts` reads the webhook paths.
Both sides of the web app use the same ones, so a number cannot differ between them.
The per-project endpoints below take the same workflow and path, as `group=<projects|loops|tools|report>&project=`. The wrapper answers the report group at `GET /metrics/report?project=` as well as at the path below, because the workflow forwards one path per group.

| Endpoint | Returns | Read by |
| -------- | ------- | ------- |
| `GET /metrics/summary?window=24h` | One object with the headline numbers of all four groups, each with its value, unit, window and the source it came from | Both sides' top rows |
| `GET /metrics/resources?window=1h&by=run` | Host series, factory series, and per-run series when `by=run`; the sampling method per point | Operations side |
| `GET /metrics/flow?window=7d` | Runs in flight, step time percentiles by step, gate waits, rework counts, first-pass rate, CI fix attempts | Both sides |
| `GET /metrics/cost?window=30d&by=step` | Tokens and cost per run, per step or per merged PR, with the ledger check | Both sides |
| `GET /metrics/workspace?window=30d` | Use by pipeline (agent and skill when they have a source), refusals by rule from `tool_use` with example texts from the workspace events, preflight failures, failure reasons by step | Self-improvement side |
| `GET /metrics/snapshots/latest` | The latest monthly snapshot's report and JSON. Webhook: `/webhook/metrics?group=snapshot` | Self-improvement side |
| `GET /runs/{run_id}/metrics` | One run: its steps with cost, time and tokens, its gate waits, its resource peak, its ledger total | The run page |
| `GET /metrics/projects?window=30d` | Each project with its runs, first-pass success, loops per run, lead time, cost per merged PR, refusals and its newest build | The project report, and a later project view |
| `GET /metrics/loops?project=&window=&by=kind` | Per loop kind: loops per run, share of runs, hours and cost added, ceiling hits and the latest causes. `by` is `kind`, `step`, `pipeline`, `build` or `target`, and `by=build` marks a side under 8 ended runs `too_few` | The project report |
| `GET /metrics/tools?project=&window=&by=build` | Tool calls and errors by tool, refusals by rule with their flags, named agent use, skill and subagent calls, script runs, and the inventory against use | The project report |
| `GET /metrics/projects/{project}/report?window=30d` | A markdown report of one project: each loop kind and tool finding with its numbers, its counted causes, and the workspace file or factory setting it points to | A person upgrading that project's workspace |

Rules every endpoint follows.

- `window` is one of `1h`, `24h`, `7d`, `30d`, `90d`. An unknown value is a 422 that lists the allowed ones.
- Each value carries `source` (`step_rows`, `run_json`, `ledger`, `sampler`, `workspace_events`, `tool_use`, `workspace_build`) and `partial: true` when part of the window has no data, such as before a field existed, so a gap is shown as a gap and never as zero.
- `project` is a layer name (lowercase letters, digits and hyphens, the names `build-workspace.sh` accepts) or `none`. An unknown project is a 404 that lists the known ones.
- Money is `cost_usd` as a number rounded to 6 places, as in the run view. Time is milliseconds. Shares are 0 to 1.
- Each value carries `unit` (`ms`, `usd`, `tokens`, `share`, `count`, `percent` or `bytes`) and `better`, which is `up` or `down`, or `neither` for a number with no better direction, such as runs in flight. One before-and-after rule then reads every metric, and a screen never colours a `neither` number.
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

The self-improvement screens are deferred, and the operations design owns what its screens show.
Until a screen reads the per-project endpoints, the project report is how a person reads a project's loops and tools: through its webhook at any time, and in the monthly snapshot.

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
Stories 1, 2, 6 and 7 are built, and shipped as one pull request: story 2 reads what story 1 records, and story 6's proof is a seeded run of story 7.
Their values already carry `unit` and `better`, which story 13 asks of every endpoint.

1. **Record the missing fields.** Step `cost_usd`, `started_at`, `last_error` and `detail` in `run.json`. Proof: a mock-stack run's `run.json` holds them.
2. **Metrics database and flow and cost endpoints.** `metrics.db`, the writer, the rebuild command, `/metrics/flow`, `/metrics/cost`, `/runs/{run_id}/metrics` and `/metrics/summary` for those two groups, the `ledger_input_tokens` and `ledger_output_tokens` step columns, the wrapper data volume, and the n8n webhook for them. Proof: the endpoints answer on the mock stack after a run.
3. **Dispatch tags.** (Built; the `hc` session carries the run id's last 8 characters rather than the whole job id, because `hc` caps a session name at 32 characters.) Session, scope, worktree and branch names from the job id and a per-attempt suffix, with a test that each name parses back to its run id and that two attempts of one job get different names. Proof: a mock-stack job's names, and a harness unit test.
4. **Host sampler and resource endpoint.** (Built.) Sampler, `samples` and `rollups`, `/metrics/resources`, the sampling method on each point, the Claude share (a reader of the host's local Claude Code session logs for token counts only, marked `partial` when unreadable), and the webhook path for it. Proof: a sampled run's scope shows under its run id.
5. **Gateway calls endpoint, ledger check and clean-up.** (Built; the ledger check is `ledger_check` on `/metrics/cost`, over the window asked for, and a step row's `ledger_estimated` marks an estimated total.) `GET /usage/calls`, the delete after `SFCT_METRICS_RETENTION_DAYS` (passed in the inference-gateway service's environment list in `stacks/ticket-agent/compose.yaml`, as `SFCT_INFERENCE_TPM_LIMIT` is, and described in `docs/guides/dev-env-setup.md` beside the gateway settings), the widened `step` column, the ledger check on gateway-routed jobs that started inside the window. Proof: a unit test of the delete and the endpoint on the mock stack.
6. **Workspace events.** The workflow adds each harness job's example refusals, the first three per rule, by an activity after the job, which writes `workspace-events.json` from the worker, with its name in `artifacts.py` and its row in `sdlc/artifacts.md`, stores it, and serves `/metrics/workspace` and its webhook. It counts no refusal: the endpoint's refusals by rule come from the `tool_use` table once story 13 adds it, and answer `partial` until then. Proof: a seeded refusal's example text shows in the endpoint.
7. **Seed runs for the mock stack.** A script that starts a fixed set of runs on the mock stack so the screens have data. Proof: the run list on the mock stack shows them.
8. **Pruning.** The daily prune of metrics rows by `SFCT_METRICS_RETENTION_DAYS`, its log line, and the same setting in the wrapper service's environment list in `compose.yaml` (story 5 adds it to the gateway's first). The prune uses the setting alone until story 9 adds snapshots. Proof: a unit test with rows past their window.
9. **Monthly snapshots.** (Built; a missing snapshot is written by the daily job, so a wrapper that was down on the 1st writes it when it starts, and a month with no runs writes none.) The first-of-month JSON snapshot and markdown report, written before that day's prune, with the prune changed to keep the month just ended until its snapshot exists, kept in a fixed folder on the wrapper's data volume, and `GET /metrics/snapshots/latest` with its `group=snapshot` webhook for the self-improvement side to link. Proof: a unit test with a month of rows, one with the first of a 31-day month showing no row is pruned before its snapshot, and the report on the mock stack.

Stories 10 to 15 add loops and tools per project workspace. Stories 10, 11, 12 and 15 record. Stories 10, 12 and 15 write into a step row's `detail`, which reaches `run.json` only with story 1, so their `run.json` proofs need story 1. Story 13 needs stories 2, 6, 7, 10, 11 and 12, and story 14 needs story 13.

10. **Record the run's workspace build.** `scripts/build-workspace.sh` replaces `.deployed-from` with a committed `.workspace-build.json` (layer, source commit, inventory). The `hc` harness reads it from each job's sandbox, on the run-start build and pin, and returns it on the job result. The workflow writes the first job's answer to `run.json` as `workspace`, a step row's build in its `detail` only when it differs from the run's, and each step's `agent:` from the pipeline on its row. The `fake` harness returns the fixture build a ticket's `sim:build-<name>` label picks, and a default one without it, so mock-stack runs have a project and seeds can make two builds. Proof: `scripts/test-build-workspace.sh` checks the file, and a run through `verify-sfct-dispatch` writes a `run.json` naming the layer and commit.
11. **Record loop causes.** Each step row's `feedback` and `answers` in `run.json`, and the spec feedback passed to the rerun `shape` row as it is to the `investigate` row. It records what the deferred self-improvement story 1 (#203) asked for, and [improvement.md](improvement.md) reads a send-back's typed text from it, so #203 can close as covered once this ships. Proof: a workflow test with a plan send-back, a question round and a CI fix writes each cause into `run.json`.
12. **Count tool use per job.** `TraceSink` keeps the `tool_use` map, `_Stream` feeds it the result line's `permission_denials` and the guard's `Matched pattern:` results, and `JobResult` and the step row's `detail` carry it. Proof: adapter tests on recorded stream-json lines with a guard block and an allow-list refusal, and a run through `verify-sfct-dispatch` writes `tool_use` into `run.json`.
13. **Loop and tool endpoints per project.** The `runs` and `steps` columns, the `tool_use` and `workspace_builds` tables, `/metrics/projects`, `/metrics/loops`, `/metrics/tools`, their webhook groups, `by=build` with the 8-run minimum, guard flags, refusals by rule on `/metrics/workspace`, the send-back rate per gate and lead time per ticket, and `better` and `unit` on every metric value, those of endpoints already built included. Proof: seeded runs (story 7) labelled with two fixture builds of the `fake` harness answer through the webhook with loops by kind, and a side under 8 runs answers `too_few`.
14. **Project report.** `GET /metrics/projects/{project}/report` and its webhook group: each loop kind and tool finding with its numbers, its counted causes and the workspace file or factory setting it points to, and one report per project in the monthly snapshot once story 9 has shipped. Proof: after seeded runs, the mock stack's report names a failing CI check and the layer's `targets.yaml` it points to.
15. **Per-attempt rows.** The runner keeps each attempt's usage and error under its job id and returns the earlier attempts' with the next result, and with the error when every attempt failed. The workflow writes them on the step row's `detail` as `attempts_usage`, the source of the retry count. `/metrics/loops` sums their tokens as tokens on retried attempts only for jobs the gateway does not count, because a gateway-counted row already holds them through the ledger total. The budget's counting stays as built. Proof: a workflow test whose first attempt fails after spending tokens shows those tokens in `attempts_usage` and in `run.json`.

The operations and self-improvement designs file the screens that read these endpoints.

## Risks

- A transient scope needs a user service manager on the lab host. The fallback is the process-group root, and the sampler names the method.
- `run.json` is written when a run ends, so a run that crashes before that has live numbers only. The wrapper backfills `runs` from the live view at each state change.
- The Claude share reads other Claude Code use from local session logs, whose format Claude Code does not promise. The sampler marks the share `partial` when it cannot read them. The captain accepted that in round 2 question 3, and the screens show Claude usage alone while the share is `partial`.
- Allow-list refusals read `permission_denials` from Claude Code's result line, and guard refusals read the guard's message text. Neither format is promised by its owner, so story 12's tests use recorded lines, and a result line without the field marks that job's refusals `partial`.
- Story 11 makes `run.json` the first lasting copy of a plan send-back's feedback and of question answers. Investigation and spec feedback already reach `feedback.json`, and a merge request send-back's text is already on the code host, in the rework comment the workflow posts on the merge request (best effort). `metrics.db` then holds that text for the retention window.
- A workspace copy edited by hand, with no build, has no `.workspace-build.json`, so its runs count under project `none` until the next build.

## References

- [direction.md](direction.md): the metrics part and the epic.
- [evidence-scoring.md](evidence-scoring.md) and [per-run-token.md](per-run-token.md): how a run's token and the gateway fit together.
- [sdlc/artifacts.md](sdlc/artifacts.md): the artifact names and their writers.
- [run-takeover.md](run-takeover.md): the `hc` session and worktree lifecycle that the tags apply to.
- [workspaces/agent-lab/README.md](../../workspaces/agent-lab/README.md): the first project layer and how `scripts/build-workspace.sh` builds a copy from it.
