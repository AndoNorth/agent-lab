---
status: superseded
date: 2026-11-26
updated: 2026-11-26
issues: [68, 73]
scope: [workflow, runner, web, workspace]
---

# Stage 1: investigate a ticket and shape a spec with a person

Superseded by [the SDLC design](../system-design/sdlc/README.md), which is shallow for now.
This page keeps the detailed stage 1 design (preflight, investigate and shape, the artifact store and the deferred live session state) until the phase pages are designed in depth.

## Problem

A run today goes from a ticket to a plan in one model call, and the person only sees a finished plan to approve or reject.
Nothing is asked until the model decides it is stuck, and the model's questions are free text with a round cap.
The plan is also built from a repo digest that the wrapper reads through the code host API, which fails with `404 Project Not Found` for a repo that is already on the lab host as a mirror.
Nothing the run learns survives it: the plan text lives in Temporal history, and the runner deletes its job directory, so the factory has no data to improve from.
A person who wants to steer a backend change has no place to see what the agent found, weigh the key decisions with their trade-offs, and approve a spec that says what the next stage needs.

## Goals

- A run on the `shaped` pipeline starts from the repo mirror aligned to latest `main`, pins that commit for the whole run, and never reads the repo through the code host API.
- An `investigate` session reads the checkout and writes `investigation.md`: findings with file citations, a `tag`, a `size`, candidate directions and what is still unknown.
- A person approves or sends back the investigation at a gate before shaping starts.
- A `shape` session writes `decisions.json` (at most ten open decisions, each with options, trade-offs and a recommendation) and a draft `spec.md` that follows the recommendations.
- The run page shows the open decisions as cards beside a live preview of the draft spec, and a person answers some or all of them and submits a round.
- Rounds repeat until no decision is open or the person approves the spec early, up to a round cap.
- An approved `spec.md` names the domains, the stack profile and the hot reload choice that the execution stage will use, in a block the workflow can read.
- Every stage output is a versioned artifact attached to the run, passed to the next session as a file, and shown on the run page.
- On run end the engine writes a run record (artifacts, answers, gate decisions, timings, tokens, outcome) to a state directory outside the workspace repo, so the factory can be improved from real runs.
- The spec gate warns, and never blocks, when the spec's domains overlap another run in flight.
- The default pipeline behaves exactly as today.
- The design and the workspace stand alone: a deployment needs nothing from a developer's personal skills, plugins or notes, and every prompt, skill, agent and schema a session uses is a file in the AI workspace or the engine repo.

## Non-Goals

- The execution and closing stages: dispatching by domain, bringing up the docker stack, hot reload, the validation pipeline, the MR and the hand back.
- Automatic gates or confidence based approval. Every gate is a person for now, and a later setting may relax it (#67).
- Taking a run over into a developer's own session (#101).
- Wayfinder style multi-session maps on an issue tracker.
- An interactive HTML review server. Only a self-contained HTML artifact is reserved, see "Visual slot".
- Writing intent files or ADRs into the workspace without review.
- Splitting the AI workspace from the factory engine onto separate machines.

## Architecture / Design

**Pipeline and steps.**
`workspace-template/pipelines/shaped.yaml` is a new pipeline in the AI workspace, selected by name at start, and `default.yaml` is unchanged.
It adds step types to the registry in `python/pipelines.py`: `prepare`, `investigate`, `approve_investigation`, `shape`, `answer_decisions` and `approve_spec`.
The two gates and the decisions round are human gates, like `approve_plan`.
After `approve_spec` the shaped pipeline continues into the existing `implement` step with the approved spec as its plan, so a shaped run still completes while the execution stage is built.
The plan text is the whole spec without its front matter, and the `factory` block is ignored until the execution stage reads it.
Today the workflow does not execute a pipeline: `TicketToMrWorkflow._execute` runs one fixed flow, the resolved pipeline is only recorded for the run page, and `Pipeline.runnable()` accepts a pipeline only when it lists exactly the built-in steps.
Stage 1 therefore adds its steps to that flow behind flags on `RunInput`, not through a generic interpreter.
`prepare` is an optional step: a pipeline that lists it stays runnable, the service sets `RunInput.prepare`, and the step runs right after `fetch_ticket`.
The later steps (`investigate`, `shape` and the three gates) join the same way, as one branch of `_execute` chosen by the pipeline's id, with the step list in the file checked against what the branch runs.
A generic interpreter that runs any listed step order is the remaining work of #73 and is not a prerequisite of this stage.
Each new behaviour is behind `workflow.patched`, and the new `RunInput` fields are appended with defaults.

**Prepare.**
`prepare` records the base commit the run works from.
The mirror is kept current by the operator's sync, which holds the GitLab token, so `prepare` does not fetch from GitLab by itself.
`prepare` is a short request to the runner (`POST /prepare`), because the runner already mounts the mirrors read only at `/mirrors`.
The worker passes the limit and records the pin: it writes `run.json` with the commit, and a retry or a later call reads the first pin back and never moves it.
The runner reads the age of the sync from the `.last-sync` stamp in that directory, and the limit is `SFCT_MIRROR_MAX_AGE_H` on the wrapper, 24 hours by default like the workspace preflight.
When the stamp is older than the limit, or the target's mirror is missing, the run fails with the sync instruction, and otherwise `prepare` pins the mirror's `main` SHA in `run.json`.
Every later session clones the target at that SHA, so the investigation, the shaping rounds and the execution stage all see the same code.
Re-aligning to a newer `main` is a closing stage action (rebase), not a stage 1 one.
For a shaped run the repo digest is not read through n8n: the agent reads the checkout itself.

**Sessions.**
`investigate` and `shape` are runner job kinds beside `plan`, run as read-only Claude Code sessions with the run's own token on the same hc dispatch harness.
Each job clones the target at the pinned SHA and runs the session read only, with `Read`, `Glob` and `Grep`.
A read only session cannot write a file, so its final reply is the artifact: the runner validates it, stores it as a session artifact of the run, and returns only a reference to it.
The runner stages what a session may read under `.factory/` in its checkout: `in-flight.json` today, and a run's earlier artifacts once the `shape` job needs them.
The prompts, the agent definition and the skills a session uses come from the AI workspace (`.claude/agents/investigator.md`, `shaper.md` and the vendored skills), named by the `agent` setting of the pipeline step.
The engine owns the artifact schemas and the gates, and the workspace owns the content of the prompts.
A session whose artifact fails schema validation gets one repair attempt with the validation errors, then fails the step.
A session never answers its own decisions: `decisions.json` only holds the agent's recommendation.
Each job also gets a read-only `context/in-flight.json`: the other runs in flight, the domains their drafts or approved specs name, the locks held and the unexpired domain state, as described in `shared-domain-locks.md`.
Sessions do not call the wrapper for it, and with one run at a time the file is usually empty.

**Artifacts.**
A run's artifacts live in a store on the runner, under an artifacts volume keyed by run id.
Each write creates an immutable version (`decisions.v2.json`), a `current` pointer names the latest, and a version records its sha256, size, the writing step, the job id of the session that wrote it (so the run page can open that session's trace) and its time.
Names come from a fixed allow list and a version suffix, sizes are capped, and the runner redacts the run token from content before it is stored.
Each artifact name has one writer: a session (`investigation.md`, `decisions.json`, `spec.md`) or the engine (`answers`, `feedback`, `run.json`).
The runner serves `GET /artifacts/{run_id}` and `GET /artifacts/{run_id}/{name}?version=N`, and a `PUT /artifacts/{run_id}/{name}` that only the worker uses, for engine artifacts, with a runner-held `SFCT_ARTIFACT_KEY` that defaults to the integration key and can be a narrower one so the runner holds nothing broader.
Session artifacts are never written over HTTP: the job that produced them writes them into the store directly, and the store refuses a write from the wrong writer.
The store warns at start-up about runs with artifacts older than `SFCT_ARTIFACT_WARN_DAYS` (90 by default) and deletes nothing, so clearing old runs is a decision for the operator.
A person's answers are never written into `decisions.json`: the worker writes them as the engine artifact `answers.vN.json`, and the next `shape` session reads both files.
The wrapper proxies reads for the UI behind an `api-run-artifact` n8n webhook, the same front door as the other run reads, so the UI gets no new origin.
The workflow carries artifact references (name, version, sha256) in step rows and gate payloads, and never the content, so Temporal history stays small.

| Artifact | Written by | Content |
| -------- | ---------- | ------- |
| `investigation.md` | `investigate` | Front matter `tag`, `size`, `base_sha`, `candidates`. Body: findings with `file:line` citations, unknowns. |
| `decisions.json` | `shape` | `destination`, `decisions` (id, title, why, options with trade-offs, recommended, status, answer), `decided` (title and gist per closed decision), `fog` (questions not yet sharp enough to decide), `adr_candidates`. At most ten decisions are open per round. |
| `spec.md` | `shape` | The spec template sections, plus a `factory` front matter block. |
| `answers.vN.json` | engine | A person's answers to one decisions round: the option id or free text per decision, and which decisions kept the agent's recommendation. |
| `feedback.vN.json` | engine | The free text and size override a person gave at the investigation or spec gate, read by the session that reruns. |
| `run.json` | engine | Base SHA, steps and durations, rounds, gate actions and who took them, tokens, outcome. |

The `factory` block of `spec.md` holds `domains` (for example `backend`, `db-migrations`, `ui`), `profile` (`backend`, `full-stack` or `docs`), `hot_reload`, `needs` (`docker-stack`, `test-runner`), `sensitivity` and `validation` (the strategy, not a test plan).
The allowed values come from `domains.yaml` in the AI workspace, so each deployment names its own domains, and the engine refuses a spec with a value that is not listed.
The `needs` values are checked against the lock types in `locks.yaml` (`shared-domain-locks.md`), and the execution stage takes those locks before it brings anything up.
The spec gate payload lists the other runs in flight whose domains overlap, and the page shows them as a warning above the approve action.

**Gates and rounds.**
The new gate payload kinds are `investigation`, `decisions` and `spec`, and the `act` actions are extended with `approve_investigation`, `answer_decisions` and `approve_spec`.
`approve_investigation` approves, or sends feedback that reruns `investigate`, and a person may change `size` before approving.
The feedback and the size override are stored as `feedback.vN.json`, and `investigation.md` is only ever written by a session.
The investigation rework loop has its own cap of three reruns.
`answer_decisions` carries one entry per decision answered: an option id, or free text, and a decision left unanswered keeps the agent's recommendation as a proposal, not an answer.
After a round the `shape` session reads `decisions.json` with the answers, folds them into `spec.md`, closes the answered decisions into `decided`, and may graduate fog entries into new open decisions.
The round cap is a workflow constant like the existing question rounds.
At the spec gate `request_changes` sends free text as `feedback.vN.json` and reruns `shape`, which revises `spec.md` without opening new decisions.
Decisions rounds and spec revisions each have their own cap of three.
When a cap is reached the person can approve the spec or cancel the run.
Restart and cancel keep working: a rerun step creates a new artifact version and never edits an old one.

**Run page.**
A stage panel replaces the plan panel for a shaped run.
At the investigation gate it renders `investigation.md` (as sanitised markdown, never raw HTML) with the size selector and the approve and feedback actions.
At the decisions gate the left column holds the decision cards, each with its title, why it matters, the options as radios with their trade-offs, a recommended badge and a free text box, and the right column holds the draft spec preview with the sections changed since the last round marked.
Below a narrow breakpoint the columns stack, preview last.
An artifacts list on every run page shows each artifact with its versions and a download link.

**Visual slot.**
A decision may carry `visual: {artifact: "visual-<id>.html"}`.
The shape reply carries the file as an extra `=== visual-<id>.html ===` section after the spec, and the engine refuses a reply where the decisions and the sections do not name the same files.
The run page renders it in an `iframe` with an empty `sandbox` (no `allow-scripts`, no same origin) and a `<meta>` CSP of `default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:` at the top of `srcdoc`, so the file must be self-contained with inline styles and inline SVG.
The content is fetched through the normal artifact route and never navigated to, so no new route or origin is exposed.

**Live session state and mid-session questions (deferred).**
Version one is turn based: a session runs to the end, writes artifacts and exits, and a person answers between sessions.
That fits investigation and shaping, but it hides what a long execution session is doing, and it cannot let the agent stop and ask.
This section records the intended direction and builds none of it.

What exists today: the hc harness runs `claude -p --output-format stream-json --verbose` and writes `events.jsonl` inside the sandbox.
The runner replays that file into the trace only after the session ends, so a run page cannot show a session while it works.
Nothing in the hc path calls the `progress` callback, and the job state holds one `progress` value that the page does not read.

The aim is that a person can follow the worker and step in:

- **State feed.**
  A running job publishes a small ordered event list: the task list the agent keeps, the current task, tool activity counts, the last message, and any file the agent writes under `work/artifacts/`.
  The runner serves it as `GET /jobs/{job_id}/events?after=<n>`, the wrapper proxies it behind the same n8n webhook front door, and the run page polls it.
  Events carry no raw tool output, and the runner redacts the run token before storing them.
- **Task list as the progress signal.**
  The execution stage follows a plan, and a plan following workflow typically keeps two records of it: the agent's task list (todos) and a ledger file in the worktree that names each completed task and its commits (the superpowers plugin writes `.superpowers/sdd/<plan>/progress.md`, for example).
  Which workflow the workspace uses is its own choice, and the engine reads only the stream and a configured ledger path.
  The task list appears in the event stream as `TodoWrite` tool calls, and the ledger is a file the runner can read.
  Both are agent written and the agent can be wrong, so the page labels them "reported by the agent".
  The engine's own checks (the commits on the branch, the validation results) stay the evidence, as in `evidence-scoring.md`.
  Whether the stream carries `TodoWrite` in the pinned Claude Code version, and whether a headless session writes the ledger, is not checked.
- **Mid-session question.**
  The agent raises a question, the session pauses, a person answers on the run page, and the session continues with the answer.
  The question uses the same shape as a decision card in `decisions.json`: a title, why it matters, options with trade-offs, a recommendation and free text.
  The workflow holds it as a gate, so a restart or a cancel keeps working, and the answer is stored as an engine artifact (`answers.vN.json`) like any other.
- **Transport.**
  Three ways to pause and resume are possible, and none is chosen:
  1. The Claude Agent SDK with a permission or tool callback that intercepts the agent's question tool, posts it to the runner and waits for the answer.
  2. A long lived `claude` process fed by stream-json input, where the answer is sent as the next user message.
  3. The current turn model, where the session ends with a question artifact and the next session resumes with the answer in its prompt.
  Option 3 needs the least new machinery and is what version one already does between rounds.
  Options 1 and 2 keep one live session, which matters when a session holds a hot reload stack or a long build that a restart would throw away.
  The choice needs a spike against the pinned Claude Code version, because the session flags the harness uses today (`-p`, `--no-session-persistence`) shape what is possible.
  **Spike result for option 2 (2026-11-27, Claude Code 2.1.328, one run on the owner's machine).**
  `claude -p --input-format stream-json --output-format stream-json --verbose --no-session-persistence` stayed alive after its first reply, took a second user message sent 12 seconds later on stdin, and answered it with a second `result` event, all in one process.
  So a person's answer can be delivered as the next user message without ending the session, and `--no-session-persistence` does not get in the way.
  Not yet checked: whether a run that is waiting for a person survives a runner restart (the process would not), whether `TodoWrite` events appear in the stream, how the agent's own question tool behaves under `-p`, and what the idle process costs.
  The next step is to pick between option 2 and option 3 on those open points, and a build still waits for the execution stage.
- **Hooks.**
  Claude Code hooks (tool use, task list and stop events) are the lightest way to produce the state feed without the SDK: a hook in the workspace `settings.json` appends an event to a file the runner tails.
  A hook only reports and never decides, so it adds no new way for a session to act.

Why it is deferred: stages 1 to 3 are specified around gates between sessions, and a live channel is a second control path through the runner, the wrapper and the workflow.
It earns its place when execution sessions run long enough that a person cannot wait for the end to see them, which is the execution stage, not stage 1.
The decision card shape, the artifact store and the gate are reused unchanged, so nothing in stage 1 blocks it.

**AI workspace and engine.**
The workspace owns: the pipeline files, the agent definitions, the vendored `grill-with-docs` and `to-spec` skills (MIT, adapted to write `decisions.json` and `spec.md` instead of holding a conversation, with the licence and attribution kept), `domains.yaml`, and the `intent/` and `adr/` directories the sessions read.
The engine owns: the step types, the schemas, the gates, the artifact store, the run record and the UI.
They are deployed to one host and coupled through a directory contract written in `workspace-template/README.md`: the files the engine reads and the files a session may expect.
Nothing in the engine hard codes a prompt, so the two can be separated later without changing the contract.
Sessions only read `intent/` and `adr/`.
A decision flagged as an ADR candidate is exported with the run record, and promoting it into the workspace is a reviewed change by a person.

**Run record and learning data.**
The artifact store is the run record: its root is `<state dir>/runs/<run id>/`, mounted read and write into the runner, and at run end the worker writes `run.json` there as the last engine artifact.
No second copy is made, and a run's directory is never deleted by the runner's own job cleanup.
The state directory is `/opt/agent-lab/workspace-state/` on the lab host: a sibling of the workspace, never inside it, because `deploy-workspace.sh` deletes files that exist only on the host and the dispatcher snapshots the workspace with `git add -A`.
Version one records, per run: rounds used, decisions opened, the share of decisions where the person kept the agent's recommendation, spec revisions requested, time spent at each gate, tokens per step and the final outcome.
Analysis is not built here: the data comes first, and the first use is a person reading it to tune the prompts.

**Security.**
Artifacts are model output and may be shaped by an injected ticket, so the UI renders them as text and sanitised markdown, the store caps names, sizes and counts, and the runner redacts the run token before anything is stored.
Scanning for the run token before commit (#103) applies to the execution stage, and the artifact redaction here is a separate, narrower rule.

## Validation

- Unit tests for the artifact store (versioning, `current` pointer, name allow list, size cap, path traversal, redaction), the schema checks for the four artifacts and the `factory` block against a `domains.yaml`.
- Registry tests: the new step types load, a pipeline that mixes them out of order is refused, and the default pipeline loads and runs unchanged.
- Workflow tests with the Temporal test environment: the shaped flow reaches each gate in order, a feedback loop reruns `investigate`, a decisions round folds answers and reopens fog, the round cap leaves only the approve and changes actions, restart after failure keeps earlier versions, and a replay of an existing history is unaffected by the new steps.
- Runner tests: the `investigate` and `shape` jobs clone at the pinned SHA, stage and read back artifacts, repair once on a schema failure, and never write outside the artifact names.
- Web tests: the investigation gate, the decision cards with a recommendation kept and overridden, the spec preview and its changed sections, the stacked narrow layout, and sanitising of markdown.
- A mock stack run on the `shaped` pipeline with the fake harness producing canned artifacts, through `verify-sfct-workflow` and `verify-sfct-web`.
- `scripts/check-token-leak.sh` extended to cover the artifact store.

## References

- `python/ticket_agent/workflows.py` (`_ask`, `_gate`, `_execute`), `python/pipelines.py` (the step registry), `python/ticket_agent/models.py` (`Step`, `ACTIONS`, `RunInput`)
- `python/agent_runner/jobs.py`, `python/agent_runner/harness/hc_dispatch.py`, `workspace-template/` (pipelines, agents, preflight)
- `docs/system-design/shared-domain-locks.md` (#93): the registry that the `needs` check and the in-flight snapshot read
- #73 configurable run pipelines, #68 factory components epic, #67 confidence and evidence scoring, #101 takeover and hand back, #103 scan staged content for the run token, #104 webhook authentication
- `docs/system-design/per-run-token.md` (the token and dispatch design this builds on)
- Matt Pocock's skills, [Wayfinder](https://aihero.dev/skills-wayfinder), `grill-with-docs` and `to-spec` (MIT): the decision map, fog and ADR vocabulary

## Open Questions

- Should a person be able to edit `spec.md` directly in the run page before approving, as a new version with the person as its writer? Version one only has the free text `request_changes`.
- Does a `small` ticket skip the shaping rounds and go from the investigation gate straight to a short spec, or does every ticket get at least one decisions round?
- Whether `run.json` should also be written to the Temporal memo for the run list.
  Retention is decided: the runner warns after 90 days and never deletes.
- Whether `prepare` should also verify that the mirror's `main` is the commit the code host reports, which needs a credential the runner holds only for pushes.
- Who owns the domain vocabulary in `domains.yaml`, and does a target restrict which domains a spec may name?
- The first versions of the vendored skills: `grill-with-docs` and `to-spec` have not been read against this design yet, so how much needs adapting is unknown.
- Whether the investigation gate and the first decisions round should be one screen when the findings are short.
- Which transport carries the live state feed and the mid-session question (Agent SDK callback, stream-json input, or the turn model), and what the pinned Claude Code version allows.
- Whether the task list in the stream and a workflow's ledger file are reliable enough to show as progress, or only as hints.

## Out of Scope

- A live state feed and mid-session questions (recorded above as deferred).
- Execution (dispatch by domain, docker stack, hot reload, migrations) and closing (validation pipeline, test-runner, rebase and push, hand back).
- Rendering agent drawn visuals.
- Metrics dashboards over the run records.
- Automatic gates, and a per-step model or effort.

## Rollout / Migration

- The shaped pipeline is opt in by name, and runs without a pipeline, or on `default`, are unchanged.
- New `RunInput` fields are appended with defaults, and each new step is behind `workflow.patched`, so runs in flight at deploy keep their old path.
- The lab host needs the artifacts volume and `/opt/agent-lab/workspace-state/` created and mounted, a step added to the deployment's operator repo (`runbooks/provision-environment.md` in the first lab's operator repo).
- The workspace is redeployed with the new agents, skills, `domains.yaml` and `shaped.yaml`.
- Back out by starting runs on `default`: the new steps are never reached.

Delivery slices, each its own issue and PR:

1. Artifact store on the runner, the four schemas and the read API, with the `api-run-artifact` webhook.
2. `prepare` step and the pinned base SHA, and the shaped runs reading the checkout instead of the code host digest.
3. `investigate` job kind and step, the investigation gate and its action, and the artifacts list on the run page.
4. `shape` job kind, the decisions round loop, the `decisions` gate and `answer_decisions`, the round cap and the schema repair.
5. Decisions cards and the spec preview on the run page, including the narrow layout.
6. `approve_spec`, the `factory` block validation against `domains.yaml` and `locks.yaml`, the overlap warning, and handing the approved spec to `implement`.
   The `context/in-flight.json` snapshot for `investigate` and `shape` jobs lands with slice 3 and reads the registry from #93 once its state table exists, and is empty until then.
7. Workspace content: `shaped.yaml`, the investigator and shaper agents, the vendored skills, `domains.yaml`, `intent/` and `adr/`, and the README contract.
8. Run record export to the state directory and the first learning fields, and the lab provisioning step.
9. The visual slot rendering, later.

## Cross-Repo Impact

- The deployment's AI workspace repo (the first lab's workspace repo, for example) gains the files in slice 7, and its preflight and settings are unchanged.
- The operator repo's docs (the first lab's operator repo, for example): `runbooks/provision-environment.md` gains the state directory and the artifacts volume, and `docs/architecture.md` gains the stage 1 flow.
- The mirror sync and the kubeconfig script are not affected.
