---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, pipeline, workspace, artifacts, evals]
---

# SDLC pipeline: a contract that teams build their workflows against

This document is a framework.
The platform fixes the phases, the gates and the artifact rules, and a team builds its own pipelines and agents inside them.
It names no skill, tool, model or agent, and it leaves the inside of each phase to its own design.

## Problem

Teams such as frontend and backend work differently.
They touch different domains, need different stacks, and prove a change in different ways.
Today the factory has one worked pipeline path, and `shaping-phase.md` designs its first two phases.
Nothing says what a team may change when it writes its own pipeline or agent, or what the platform guarantees to it in return.
Without that contract, every team's pipeline is a one-off that the run page, takeover, the gates and the evals cannot rely on, and a mistake in one team's workflow can break the others on the shared host.

## Goals

- Fix five phases for every team, in order: preflight, investigate, shape, execute, close.
- Split ownership in writing: what the platform owns and guarantees, and what a team owns and may change.
- Let a team add or change a pipeline and its agents in its own AI workspace repo without changing this repo.
- Ship a workspace template that runs out of the box, and a validator that checks any workspace against the contract at load.
- Give every artifact a name, one writer and a phase, so a pipeline can be checked and a person can step into any phase.
- Build the evals in this repo, so a workflow's quality is measured the same way for every team.
- Follow industry conventions where one exists, so a team's agents are portable.

## Non-Goals

- The inside of a phase: `shaping-phase.md` covers investigate and shape for stage 1, and execute and close get their own designs.
- An agent roster, and an agent-building framework. A roster is the catalogue of agents teams contribute, which is deferred, and a builder can come after the template and validator prove the contract.
- Letting a team define its own phases or remove a mandatory gate.
- Validation of a change after it is merged, which `post-factory-validation.md` places outside the factory.
- A sandbox for team code. That is the long-term goal in `ARCHITECTURE.md`.

## Architecture / Design

### Where things live

| Repo | Holds | Changed by |
| ---- | ----- | ---------- |
| This repo (the factory) | The engine, the contract and its schemas, the workspace validator, the evals harness and its base cases, and `workspace-template/`, an example workspace that works out of the box | The platform team |
| A team's AI workspace repo, one per deployment such as the ozzy2 factory | Pipelines, agent definitions, skills, domains, locks, repo map, prompts, team checks and team eval cases | Any team that works in it |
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

### Task attributes

| Attribute | Values | Set by | Decides |
| --------- | ------ | ------ | ------- |
| `tag` | `feature`, `fix`, `chore`, `refactor` | investigate | Which workflows run, for example reproducing a bug first for a `fix`. |
| `size` | `small`, `medium`, `large` | investigate, a person may override at the gate | Whether shape writes a spec and a plan, and how deep close goes. |
| `sensitivity` | for example `high`, `medium`, `low` | the workspace default, a person may change it per run | How many optional gates a person sees. A mandatory gate stays mandatory at every level. |

The attributes are written once and read by the engine, so a workflow never infers them again.
A team's pipeline says which workflows depend on which attribute, and the validator can check it.

### Phase contracts

Each contract is what the platform requires.
The workspace template shows one way to fill each, and a team replaces the workflows as its work needs.

#### 1. Preflight

Purpose: prove the run can start, and pin what it works on.
The platform requires: the ticket read, the repo aligned to latest `main` with the commit pinned, and the credentials, domains and locks the run needs checked.
Gate: none. A failed check fails the run before any session starts, with a message that names the fix.
Required artifacts: `preflight.json` (the ticket as read, the pinned `base_sha`, the checks and their results).
Team fills: extra checks, such as a team's own service being up.

#### 2. Investigate

Purpose: build enough context to shape, and no more.
It gathers what is known, never chooses a solution, and settles the task's identity.
The platform requires: a read-only session over the pinned checkout, and a person's approval.
Gate: a person approves the investigation or sends it back with feedback, and may change the size. Mandatory.
Required artifacts: `investigation.md` (findings with `file:line` citations, `tag`, `size`, candidate directions, what is unknown).
Team fills: what to look at (a frontend team's investigation reads components and design tokens, a backend team's reads handlers and migrations), and a reproduction workflow for a `fix`.

#### 3. Shape

Purpose: turn the investigation into an intent that execute can follow without asking.
The decisions are made here, and the agent never answers them.
The platform requires: decisions answered by a person in rounds, and for `size` above `small` an approved spec.
Gate: a person answers decisions and approves the spec. Mandatory when a spec is written.
Required artifacts: `decisions.json`, `answers.vN.json` (engine), `spec.md` with its `factory` block (domains, profile, needs, validation strategy), and `plan.md` when a plan is written.
Team fills: the domains and profiles the spec may name, the decisions a team always wants asked, and the spec's extra sections.
A `small` task with no ambiguity may skip the spec and plan, and still states its intent in `spec.md` in a few lines.

#### 4. Execute

Purpose: make the change the spec describes, in the run's own worktree and Docker stack.
The platform requires: the locks the spec's `needs` name are taken before anything comes up, and the change matches the spec.
Gate: none by default, and a person is asked only when the agent raises a point it cannot settle. Optional gates by `sensitivity`.
Required artifacts: the change itself (a branch of commits on the pinned base), `execution.md` (what was built, what was checked, what is left), and the trace.
Team fills: the implementing agent, its skills, and its working rules, such as test first for a `fix`.
Execute never pushes to the main branch and never opens the merge request.

#### 5. Close

Purpose: prove the change, put it in front of a person and hand over.
The platform requires: the checks the spec's validation strategy names have run, the branch is rebased and pushed, a merge request is open with a summary, and a person reviews it.
Gate: a person reviews the merge request and merges it. Mandatory, and the factory never merges.
Required artifacts: `validation.md` (the test plan if any, and the results), `summary.md` (intent, validation, risk; it becomes the merge request description) and `run.json`. `review.md` when a review ran.
Team fills: what the checks are and how they run, and what a review looks for.
The run ends at the merged change.
Validation against a running environment after the merge is outside the factory (`post-factory-validation.md`), and a failure there becomes a new ticket and a new run.

### Artifacts

One writer per name, as in `shaping-phase.md`: a session writes its own artifacts and the engine writes the rest.
Each write is a new immutable version, and the workflow carries references and never content.
Required artifacts have a JSON Schema, or a front matter schema for a markdown file, in this repo.
A team may add artifacts under its own prefix, such as `team-frontend/visual-diff.json`, which the store keeps and shows and the engine never reads.

| Artifact | Phase | Writer | State |
| -------- | ----- | ------ | ----- |
| `preflight.json` | preflight | engine | proposed |
| `investigation.md` | investigate | session | designed in `shaping-phase.md` |
| `feedback.vN.json` | investigate, shape | engine | designed in `shaping-phase.md` |
| `decisions.json` | shape | session | designed in `shaping-phase.md` |
| `answers.vN.json` | shape | engine | designed in `shaping-phase.md` |
| `spec.md` | shape | session | designed in `shaping-phase.md` |
| `plan.md` | shape | session | proposed |
| `execution.md` | execute | session | proposed |
| `validation.md` | close | session | proposed |
| `review.md` | close | session | proposed |
| `summary.md` | close | session | proposed |
| `run.json` | close | engine | designed in `shaping-phase.md` |

A phase may not start until the artifacts its inputs name exist.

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

Loading a workspace today checks a pipeline's step list against the steps the engine runs (`shaping-phase.md`).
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
The harness runs a pipeline against fixed cases, with the real harness or a recorded one, and scores each phase's artifacts against the contract and against expected results.
Three layers:

- **Contract evals** (platform): the schemas and phase rules hold for every artifact a run wrote. They need no model and run in CI.
- **Phase evals** (platform and team): given a recorded input artifact, does the phase's workflow produce an artifact a person would approve? The platform ships base cases for the template workspace, and a team adds cases for its own domains beside its workspace.
- **Run evals** (platform): a whole run on a seeded ticket reaches a merge request that passes the case's checks, with cost and turns recorded.

Scores and costs are written to the run record, so a change to an agent can be compared with the one before it.

### Risk: team code runs unsandboxed

A team's agent runs on the shared host as the dispatching person, with that person's token, in a worktree that is not a jail.
A badly written or malicious workflow can read what that person can read.
Until sandboxes exist, the validator, the mandatory gates, code review of the workspace repo and the token's own scope are the guards, and the workspace repo's review rules are part of the deployment's security.

## Validation

- A load test per validator rule, each with a workspace that breaks only that rule.
- The template workspace passes the validator and runs all five phases on the mock stack (`scripts/stack.sh mock up`) with the fake harness.
- Each required artifact has a schema check at write time, and the store already refuses a write from the wrong writer.
- The contract evals run in CI against the template workspace and against a second, deliberately different workspace, so the contract is not tuned to one.

## References

- `docs/system-design/shaping-phase.md`: investigate and shape for stage 1, and the artifact store.
- `docs/system-design/post-factory-validation.md`: where the run ends.
- `docs/system-design/shared-domain-locks.md`: the locks preflight and execute take.
- `docs/system-design/run-takeover.md`: a person stepping into a phase.
- `docs/guides/repo-setup.md`: how a workspace is wired to a platform.
- `workspace-template/`: the example workspace and its pipelines.
- `ARCHITECTURE.md`: the planes these phases run across.

## Open Questions

- Who picks the pipeline for a ticket: the person at Start from the ones the workspace lists, a ticket label, or the spec's domains?
  The recommendation is the person at Start, with a workspace default, and the spec's domains used only to warn.
- Is a team's workspace one repo per deployment, with every team's pipelines in it, or may a team have its own?
  The assumption here is one per deployment, as today.
- Where do a team's eval cases live, and does the platform harness run them from the workspace checkout?
- How is the contract versioned, and how long does the engine support an older version?
- Does preflight take the locks, or only check they exist, with the lock taken at the start of execute?
- Is `plan` its own workflow in shape or a section of `spec.md`?
  The `default` pipeline writes a plan and no spec, which suggests a plan is the smaller form.
- What is the full set of `sensitivity` levels, and which gates does each add?
- Should close open the merge request itself, as `open_mr` does today, or stop at a pushed branch?
- Which standards in the table are adopted now and which wait until the harness can use them?

## Out of Scope

- The inside of execute and close, which come next as their own designs.
- The agent roster and an agent-building framework.
- Pipelines for work that is not a ticket (a spike, a platform change).

## Rollout / Migration

1. Add `phase` to the step registry and show it on the run page, with no change to behaviour.
2. Write the schemas for the required artifacts and the validator, starting with phase order and mandatory gates, and run it on `workspace-template/`.
3. Add the contract version to the workspace and have the engine check it at load.
4. Add the contract evals to CI, then the phase evals for the template workspace.
5. Move the ozzy2 workspace onto named phases, and let a team add its first pipeline there.
6. Add `preflight.json`, `execution.md` and `summary.md` as their workflows are built.
