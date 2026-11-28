---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, pipeline, workspace, artifacts, evals]
---

# SDLC: a contract that teams build their workflows against

This document is a framework.
The platform fixes the phases, the gates and the artifact rules, and a team builds its own pipelines and agents inside them.
It names no skill, tool, model or agent, and it leaves the inside of each phase to its own design.

## Problem

Teams such as frontend and backend work differently.
They touch different domains, need different stacks, and prove a change in different ways.
Today the factory has one worked pipeline path, and the first phases are designed in detail.
Nothing says what a team may change when it writes its own pipeline or agent, or what the platform guarantees to it in return.
Nothing the run learns survives it: the plan text lives in Temporal history, and the runner deletes its job directory, so the factory has no data to improve from.
Without that contract, every team's pipeline is a one-off that the run page, takeover, the gates and the evals cannot rely on, and a mistake in one team's workflow can break the others on the shared host.

## Goals

- Fix five phases for every team, in order: preflight, investigate, shape, execute, close.
- Split ownership in writing: what the platform owns and guarantees, and what a team owns and may change.
- Let a team add or change a pipeline and its agents in its own AI workspace repo without changing this repo.
- Ship a workspace template that runs out of the box, and a validator that checks any workspace against the contract at load.
- Give every artifact a name, one writer and a phase, so a pipeline can be checked and a person can step into any phase.
- Keep the evals in this repo, so a workflow's quality is measured the same way for every team (detailed later).
- Follow industry conventions where one exists, so a team's agents are portable.

## Non-Goals

- The inside of a phase, which each phase page covers. Execute and close are not designed yet.
- An agent roster, and an agent-building framework. A roster is the catalogue of agents teams contribute, which is deferred, and a builder can come after the template and validator prove the contract.
- Letting a team define its own phases or remove a mandatory gate.
- Validation of a change after it is merged, which `post-factory-validation.md` places outside the factory.
- A sandbox for team code. That is the long-term goal in `ARCHITECTURE.md`.

## Architecture / Design

### Where things live

| Repo | Holds | Changed by |
| ---- | ----- | ---------- |
| This repo (the factory) | The engine, the contract and its schemas, the workspace validator, the evals harness and its base cases, and `workspace-template/`, an example workspace that works out of the box | The platform team |
| A team's AI workspace repo, one per deployment (`cs-agent-lab` for the ozzy2 factory) | Pipelines, agent definitions, skills, domains, locks, repo map, prompts, team checks and team eval cases | Any team that works in it |
| The deployment's operator repo | Where the stack runs, its settings and credentials | The operator |

The template in this repo is the reference.
A team starts a workspace by copying it, and the validator tells it when a change breaks the contract.
The factory reads the workspace at run start, so a team's change ships by merging to its workspace repo and needs no factory release.

### Vocabulary

| Term | Meaning |
| ---- | ------- |
| Run | One pass of one ticket through a pipeline, with a durable run record. |
| Pipeline | An ordered list of steps in the workspace (`pipelines/*.yaml`). A team may have several. |
| Phase | One of the five fixed stages. Each owes the next its required artifacts. |
| Workflow | A unit of work inside a phase: a session that reads and writes artifacts, an engine action, or a gate. Today a pipeline step is one workflow. |
| Gate | A point where the run waits for a person to approve, answer or send back. |
| Artifact | A named, versioned output of a workflow with exactly one writer. |
| Task attributes | `tag`, `size` and `sensitivity`, set early and read by later phases. |

### Who owns what

| | Platform owns and guarantees | Team owns and may change |
| - | ---------------------------- | ------------------------ |
| Phases | The five phases, their order, and that a run cannot skip one | Which workflows run inside a phase |
| Gates | The mandatory gates and their loop caps | Extra gates, and the `sensitivity` levels that add them |
| Artifacts | The required artifacts, their names, schemas and single writer | Extra artifacts under a team prefix, and the content of the free-text parts |
| Agents | How a session is dispatched, its token and its budget | The agent definitions, prompts and skills a workflow names |
| Stack | The locks and the run's own Docker stack | The domains, the stack profiles and what each needs |
| Checks | That the checks the spec names have run before close | What the checks are: a test command, a visual diff, a lint |
| Record | The run record, the trace and the usage | Nothing |

A team changes only the right column.
A change that needs the left column goes to the platform and bumps the contract version.

### The path

```
preflight -> investigate -> shape -> execute -> close
   |             |            |         |          |
 ready?       context      intent    the change   merge
              + size       + spec                 request
```

A phase ends when its exit criteria hold and its gate, if it has one, is passed.
A person's send-back at a gate reruns the workflow that wrote the artifact, with the person's feedback as an input, up to a cap.
Any phase can end the run as failed or cancelled, and the run record says in which phase and why.

### Choosing a pipeline

The person who dispatches a run picks its pipeline at Start, from the pipelines the workspace lists, and the workspace names a default.
The choice is made once, at dispatch, and a run keeps its pipeline.
For now the workspace holds a single pipeline, the full default workflow, so the choice is one option.
That single pipeline is what validates the framework end to end before a team adds a second.

### Task attributes

| Attribute | Values | Set by | Decides |
| --------- | ------ | ------ | ------- |
| `tag` | `feature`, `fix`, `chore`, `refactor` | investigate | Which workflows run, for example reproducing a bug first for a `fix`. |
| `size` | `small`, `medium`, `large` | investigate, a person may override at the gate | Whether shape writes a spec and a plan, and how deep close goes. |
| `sensitivity` | for example `high`, `medium`, `low` | the workspace default, a person may change it per run | How many optional gates a person sees. A mandatory gate stays mandatory at every level. |

The attributes are written once and read by the engine, so a workflow never infers them again.
A team's pipeline says which workflows depend on which attribute, and the validator can check it.

### Phase contracts

Each phase has its own page with the contract the platform requires and what a team fills.
The workspace template shows one way to fill each, and a team replaces the workflows as its work needs.

| Phase | Purpose | Gate | Required artifacts | Design |
| ----- | ------- | ---- | ------------------ | ------ |
| Preflight | Prove the run can start and pin what it works on | None, a failed check fails the run | `preflight.json` | [preflight.md](preflight.md) |
| Investigate | Build enough context to shape, and no more | A person approves the investigation | `investigation.md` | [investigate.md](investigate.md) |
| Shape | Turn the investigation into an intent execute can follow | A person answers decisions and approves the spec | `decisions.json`, `spec.md`, `plan.md` when written | [shape.md](shape.md) |
| Execute | Make the change the spec describes | None by default | the change, `execution.md` | [execute.md](execute.md), not designed |
| Close | Prove the change and hand it over | A person reviews and merges | `validation.md`, `summary.md`, `run.json` | [close.md](close.md), not designed |

The run ends at the merged change.
Validation against a running environment after the merge is outside the factory (`post-factory-validation.md`), and a failure there becomes a new ticket and a new run.

### Artifacts

One writer per name: a session writes its own artifacts and the engine writes the rest.
Each write is a new immutable version, and the workflow carries references and never content.
Required artifacts have a JSON Schema, or a front matter schema for a markdown file, in this repo.
A team may add artifacts under its own prefix, such as `team-frontend/visual-diff.json`, which the store keeps and shows and the engine never reads.

| Artifact | Phase | Writer | State | Content |
| -------- | ----- | ------ | ----- | ------- |
| `preflight.json` | preflight | engine | proposed | The ticket as read, the pinned `base_sha`, the checks and their results. |
| `investigation.md` | investigate | session | designed | Front matter `tag`, `size`, `base_sha`, `candidates`. Body: findings with `file:line` citations, unknowns. |
| `feedback.vN.json` | investigate, shape | engine | designed | The free text and size override a person gave at the investigation or spec gate, read by the session that reruns. |
| `decisions.json` | shape | session | designed | `destination`, `decisions` (id, title, why, options with trade-offs, recommended, status, answer), `decided` (title and gist per closed decision), `fog` (questions not yet sharp enough to decide), `adr_candidates`. At most ten decisions are open per round. |
| `answers.vN.json` | shape | engine | designed | A person's answers to one decisions round: the option id or free text per decision, and which decisions kept the agent's recommendation. |
| `spec.md` | shape | session | designed | The spec template sections, plus a `factory` front matter block. |
| `plan.md` | shape | session | proposed | The ordered tasks for execute, when a plan is written. |
| `execution.md` | execute | session | proposed | What was built, what was checked, what is left. |
| `validation.md` | close | session | proposed | The test plan if any, and the results. |
| `review.md` | close | session | proposed | The findings of a review, when one ran. |
| `summary.md` | close | session | proposed | Intent, validation and risk. It becomes the merge request description. |
| `run.json` | close | engine | designed | Base SHA, steps and durations, rounds, gate actions and who took them, tokens, outcome. |

A phase may not start until the artifacts its inputs name exist.

#### The artifact store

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

### How today's pipelines map

| Step type today | Phase |
| --------------- | ----- |
| `fetch_ticket`, `prepare` | preflight |
| `investigate`, `approve_investigation` | investigate |
| `shape`, `answer_decisions`, `approve_spec` | shape |
| `plan`, `approve_plan` (the `default` pipeline) | shape, with the plan standing in for a spec |
| `implement` | execute |
| `open_mr`, `review_mr`, `comment` | close |

The `default` pipeline runs the same path with fewer phases written out, and the `shaped` pipeline is the first to name investigate and shape.
Adding a `phase` field to each step is how a pipeline file is held to this framework.

### The validator

Loading a workspace today checks a pipeline's step list against the steps the engine runs (see "How the engine runs a pipeline today").
The validator extends that into a check a team runs in its own repo and the engine runs again at load.
It is one command in this repo, run against a workspace path, and it checks:

- Every step has a `phase`, the phases appear in order, and none of the five is missing.
- Each step's inputs are produced by an earlier step.
- Every mandatory gate is present, and no `sensitivity` value removes one.
- Every agent a step names exists, and its definition parses.
- Every domain, profile and lock a spec may name is declared in the workspace.
- Every loop has a cap.
- Extra artifacts use the team prefix and no required name.
- The workspace declares the contract version it was written against, and the engine refuses a version it does not support.

A workspace that fails is not loaded, and the run does not start.

### Standards

The framework leans on conventions that already exist, so a team's work is portable and a new engineer finds familiar things.
These are the direction, and each is adopted only where it fits the current harness.

| Concern | Convention |
| ------- | ---------- |
| Repo context for an agent | `AGENTS.md` |
| Agent definitions | Claude Code subagent files, markdown with front matter, in `.claude/agents/` |
| Reusable instructions | Agent Skills (`SKILL.md` folders) |
| Tools an agent can reach | The Model Context Protocol |
| Artifact shape | JSON Schema |
| Traces and usage | OpenTelemetry GenAI semantic conventions, as an export of the run record |
| Pipeline file | Plain YAML in the workspace, with its own schema |

### Evals

Evals live in this repo, with the engine, so every team's workflow is measured the same way and a platform change can be checked against every workspace.
The first layer is the contract itself: the schemas and phase rules hold for every artifact a run wrote, with no model needed.
The harness, the phase and run evals and where a team's cases live are left to their own design.

### Risk: team code runs unsandboxed

A team's agent runs on the shared host as the dispatching person, with that person's token, in a worktree that is not a jail.
A badly written or malicious workflow can read what that person can read.
Until sandboxes exist, the validator, the mandatory gates, code review of the workspace repo and the token's own scope are the guards, and the workspace repo's review rules are part of the deployment's security.

### How the engine runs a pipeline today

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

#### Sessions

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

#### Gates

The new gate payload kinds are `investigation`, `decisions` and `spec`, and the `act` actions are extended with `approve_investigation`, `answer_decisions` and `approve_spec`.
Restart and cancel keep working: a rerun step creates a new artifact version and never edits an old one.

#### Run page

A stage panel replaces the plan panel for a shaped run.
An artifacts list on every run page shows each artifact with its versions and a download link.

#### AI workspace and engine

The workspace owns: the pipeline files, the agent definitions, the vendored `grill-with-docs` and `to-spec` skills (MIT, adapted to write `decisions.json` and `spec.md` instead of holding a conversation, with the licence and attribution kept), `domains.yaml`, and the `intent/` and `adr/` directories the sessions read.
The engine owns: the step types, the schemas, the gates, the artifact store, the run record and the UI.
They are deployed to one host and coupled through a directory contract written in `workspace-template/README.md`: the files the engine reads and the files a session may expect.
Nothing in the engine hard codes a prompt, so the two can be separated later without changing the contract.
Sessions only read `intent/` and `adr/`.
A decision flagged as an ADR candidate is exported with the run record, and promoting it into the workspace is a reviewed change by a person.

#### Run record and learning data

The artifact store is the run record: its root is `<state dir>/runs/<run id>/`, mounted read and write into the runner, and at run end the worker writes `run.json` there as the last engine artifact.
No second copy is made, and a run's directory is never deleted by the runner's own job cleanup.
The state directory is `/opt/agent-lab/workspace-state/` on the lab host: a sibling of the workspace, never inside it, because `deploy-workspace.sh` deletes files that exist only on the host and the dispatcher snapshots the workspace with `git add -A`.
Version one records, per run: rounds used, decisions opened, the share of decisions where the person kept the agent's recommendation, spec revisions requested, time spent at each gate, tokens per step and the final outcome.
Analysis is not built here: the data comes first, and the first use is a person reading it to tune the prompts.

#### Security

Artifacts are model output and may be shaped by an injected ticket, so the UI renders them as text and sanitised markdown, the store caps names, sizes and counts, and the runner redacts the run token before anything is stored.
Scanning for the run token before commit (#103) applies to the execution stage, and the artifact redaction here is a separate, narrower rule.

#### What stage 1 had to preserve

- Every stage output is a versioned artifact attached to the run, passed to the next session as a file, and shown on the run page.
- On run end the engine writes a run record (artifacts, answers, gate decisions, timings, tokens, outcome) to a state directory outside the workspace repo, so the factory can be improved from real runs.
- The default pipeline behaves exactly as today.
- The design and the workspace stand alone: a deployment needs nothing from a developer's personal skills, plugins or notes, and every prompt, skill, agent and schema a session uses is a file in the AI workspace or the engine repo.

## Validation

- A load test per validator rule, each with a workspace that breaks only that rule.
- The template workspace passes the validator and runs all five phases on the mock stack (`scripts/stack.sh mock up`) with the fake harness.
- Each required artifact has a schema check at write time, and the store already refuses a write from the wrong writer.
- The contract checks run in CI against the template workspace.

Stage 1 tests:

- Unit tests for the artifact store (versioning, `current` pointer, name allow list, size cap, path traversal, redaction), the schema checks for the four artifacts and the `factory` block against a `domains.yaml`.
- Registry tests: the new step types load, a pipeline that mixes them out of order is refused, and the default pipeline loads and runs unchanged.
- Workflow tests with the Temporal test environment: the shaped flow reaches each gate in order, a feedback loop reruns `investigate`, a decisions round folds answers and reopens fog, the round cap leaves only the approve and changes actions, restart after failure keeps earlier versions, and a replay of an existing history is unaffected by the new steps.
- Runner tests: the `investigate` and `shape` jobs clone at the pinned SHA, stage and read back artifacts, repair once on a schema failure, and never write outside the artifact names.
- Web tests: the investigation gate, the decision cards with a recommendation kept and overridden, the spec preview and its changed sections, the stacked narrow layout, and sanitising of markdown.
- A mock stack run on the `shaped` pipeline with the fake harness producing canned artifacts, through `verify-sfct-workflow` and `verify-sfct-web`.
- `scripts/check-token-leak.sh` extended to cover the artifact store.

## References

- `docs/system-design/post-factory-validation.md`: where the run ends.
- `docs/system-design/shared-domain-locks.md`: the locks preflight and execute take.
- `docs/system-design/run-takeover.md`: a person stepping into a phase.
- `docs/guides/repo-setup.md`: how a workspace is wired to a platform.
- `workspace-template/`: the example workspace and its pipelines.
- `ARCHITECTURE.md`: the planes these phases run across.
- `python/ticket_agent/workflows.py` (`_ask`, `_gate`, `_execute`), `python/pipelines.py` (the step registry), `python/ticket_agent/models.py` (`Step`, `ACTIONS`, `RunInput`)
- `python/agent_runner/jobs.py`, `python/agent_runner/harness/hc_dispatch.py`, `workspace-template/` (pipelines, agents, preflight)
- `docs/system-design/shared-domain-locks.md` (#93): the registry that the `needs` check and the in-flight snapshot read
- #73 configurable run pipelines, #68 factory components epic, #67 confidence and evidence scoring, #101 takeover and hand back, #103 scan staged content for the run token, #104 webhook authentication
- `docs/system-design/per-run-token.md` (the token and dispatch design this builds on)
- Matt Pocock's skills, [Wayfinder](https://aihero.dev/skills-wayfinder), `grill-with-docs` and `to-spec` (MIT): the decision map, fog and ADR vocabulary

## Open Questions

- ~~Who picks the pipeline for a ticket?~~ The person who dispatches, at Start, from the workspace's list. One pipeline exists for now.
- Is a team's workspace one repo per deployment, with every team's pipelines in it, or may a team have its own?
  The assumption here is one per deployment, as today.
- How is the contract versioned, and how long does the engine support an older version?
- Does preflight take the locks, or only check they exist, with the lock taken at the start of execute?
- Is `plan` its own workflow in shape or a section of `spec.md`?
  The `default` pipeline writes a plan and no spec, which suggests a plan is the smaller form.
- What is the full set of `sensitivity` levels, and which gates does each add?
- Should close open the merge request itself, as `open_mr` does today, or stop at a pushed branch?
- Which standards in the table are adopted now and which wait until the harness can use them?
- Whether `run.json` should also be written to the Temporal memo for the run list.
  Retention is decided: the runner warns after 90 days and never deletes.

## Out of Scope

- The inside of execute and close, which come next as their own designs.
- The agent roster and an agent-building framework.
- Pipelines for work that is not a ticket (a spike, a platform change).
- Metrics dashboards over the run records.

## Rollout / Migration

1. Add `phase` to the step registry and show it on the run page, with no change to behaviour.
2. Write the schemas for the required artifacts and the validator, starting with phase order and mandatory gates, and run it on `workspace-template/`.
3. Add the contract version to the workspace and have the engine check it at load.
4. Add the contract checks to CI, then the evals design.
5. Move `cs-agent-lab` onto named phases with its single default pipeline, and let a team add a second pipeline there once the first is validated.
6. Add `preflight.json`, `execution.md` and `summary.md` as their workflows are built.

Stage 1 (investigate and shape):

- The shaped pipeline is opt in by name, and runs without a pipeline, or on `default`, are unchanged.
- New `RunInput` fields are appended with defaults, and each new step is behind `workflow.patched`, so runs in flight at deploy keep their old path.
- The lab host needs the artifacts volume and `/opt/agent-lab/workspace-state/` created and mounted, a step added to the deployment's operator repo (`runbooks/provision-environment.md` in `cs-agent-lab-support` for the ozzy2 lab).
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

- The deployment's AI workspace repo (`cs-agent-lab` for the ozzy2 lab) gains the files in slice 7, and its preflight and settings are unchanged.
- The operator repo's docs (`cs-agent-lab-support` for the ozzy2 lab): `runbooks/provision-environment.md` gains the state directory and the artifacts volume, and `docs/architecture.md` gains the stage 1 flow.
- The mirror sync and the kubeconfig script are not affected.
