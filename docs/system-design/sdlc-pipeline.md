---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, pipeline, workspace, artifacts]
---

# SDLC pipeline: the phases a run moves through

This document is a framework.
It names the phases, what each one must hand to the next, and where a person decides.
It does not choose skills, tools or agents, and it leaves each phase's workflows to their own designs.

## Problem

A run follows a pipeline of steps, and `shaping-phase.md` designs the first two phases in detail.
Nothing says what the whole path is: which phases exist, what output each one owes, which parts depend on the kind of task, and where a person gates progress.
Without that, each new workflow is designed in isolation, the artifacts have no shared rule, and a pipeline in an AI workspace has nothing to be checked against.
A person's own development process has the same shape (look, decide, build, finish), and the factory should follow it so that a person can step into any phase and know what they are looking at.

## Goals

- Define five phases, in order: preflight, investigate, shape, execute, close.
- For each phase, state its purpose, its inputs, the artifacts it must produce, its exit criteria and where a person gates it.
- Define the task attributes (`tag`, `size`, `sensitivity`) that decide which workflows inside a phase run and how many gates a person sees.
- Give every artifact a name, one writer and a phase, so a pipeline can be validated against the framework.
- Show how today's pipeline steps map onto the phases, so the framework describes what exists and not only what is planned.
- Stay independent of any specific skill, tool, model or agent definition.

## Non-Goals

- The inside of a phase: `shaping-phase.md` covers investigate and shape for stage 1, and execute and close get their own designs.
- An agent roster. Which agent runs a workflow is a choice of the AI workspace, and the roster is deferred.
- Validation after the change is merged, which `post-factory-validation.md` places outside the factory.
- A new state machine for the run. The workflow engine and its gates stay as designed.

## Architecture / Design

### Vocabulary

| Term | Meaning |
| ---- | ------- |
| Run | One pass of one ticket through a pipeline, with a durable run record. |
| Pipeline | An ordered list of steps in the AI workspace (`pipelines/*.yaml`). |
| Phase | A named stage of the path. Each phase groups one or more workflows and owes the next phase its artifacts. |
| Workflow | A unit of work inside a phase: a session that reads and writes artifacts, an engine action, or a gate. Today a pipeline step is one workflow. |
| Gate | A point where the run waits for a person to approve, answer or send back. |
| Artifact | A named, versioned output of a workflow with exactly one writer. |
| Task attributes | `tag`, `size` and `sensitivity`, set early and read by later phases. |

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
Phases are the framework's fixed vocabulary, and a pipeline may leave a phase out only where the rules below allow.

### Task attributes

| Attribute | Values | Set by | Decides |
| --------- | ------ | ------ | ------- |
| `tag` | `feature`, `fix`, `chore`, `refactor` | investigate | Which investigate and execute workflows run, for example reproducing a bug first for a `fix`. |
| `size` | `small`, `medium`, `large` | investigate, a person may override at the gate | Whether shape writes a spec and a plan, and how deep close goes. |
| `sensitivity` | for example `high`, `medium`, `low` | the workspace default, a person may change it per run | How many optional gates a person sees. A mandatory gate stays mandatory at every level. |

The attributes are written once into the investigation and read by the engine, so a workflow never infers them again.
A workflow that depends on an attribute says so in the pipeline, and the pipeline file can be checked for it.

### Phase contracts

#### 1. Preflight

Purpose: prove the run can start and cut it off from anything that would move under it.
Workflows: fetch the ticket, align the repo mirror to latest `main` and pin the commit, check that the credentials and domains the run needs exist, and take any locks a run known at this point needs.
Gate: none. A failed check fails the run before any session starts, with a message that names the fix.
Artifacts: `preflight.json` (the ticket as read, the pinned `base_sha`, the checks and their results).
Exit criteria: the ticket is readable, the base is pinned, and nothing the run needs is missing.

#### 2. Investigate

Purpose: build enough context to shape, and no more.
It gathers what is known, never chooses a solution, and settles the task's identity.
Workflows: a read-only session over the pinned checkout. For a `fix`, a workflow that reproduces the bug and records how.
Gate: a person approves the investigation or sends it back with feedback and may change the size. Mandatory.
Artifacts: `investigation.md` (findings with `file:line` citations, `tag`, `size`, candidate directions, what is unknown).
Exit criteria: `tag` and `size` are set, the findings are cited, and a person has approved.

#### 3. Shape

Purpose: turn the investigation into an intent that execute can follow without asking.
Shaping is where the decisions are made, and the agent never answers them.
Workflows: align on the decisions with a person, in rounds. For `size` above `small`, write a spec. For `size` `large` or real sequencing risk, write a plan.
Gate: a person answers decisions and approves the spec. Mandatory when a spec is written.
Artifacts: `decisions.json`, `answers.vN.json` (engine), `spec.md` with its `factory` block (domains, profile, needs, validation strategy), and `plan.md` when a plan is written.
Exit criteria: no decision is open, the spec names what execute needs, and a person has approved.
A `small` task with no ambiguity may skip the spec and plan, and still states its intent in `spec.md` in a few lines.

#### 4. Execute

Purpose: make the change the spec describes, in the run's own worktree and Docker stack.
Workflows: take the locks the spec's `needs` name, bring up the stack, implement against the spec or plan, and check as it goes.
For a `fix` and for logic changes, a failing test comes first.
Gate: none by default, and a person is asked only when the agent raises a point it cannot settle. Optional gates by `sensitivity`.
Artifacts: the change itself (a branch of commits on the pinned base), `execution.md` (what was built, what was checked, what is left), and the agent's trace.
Exit criteria: the change matches the spec, and the checks the spec's validation strategy names have run.
Execute does not push to the main branch, and it does not open the merge request.

#### 5. Close

Purpose: prove the change, put it in front of a person and hand over.
Workflows: validate against the spec (a test plan written now that real details exist, when the task warrants one), review for intent and quality, write the summary, rebase onto latest `main`, push, and open the merge request.
Gate: a person reviews the merge request and merges it. Mandatory, and the factory never merges.
Artifacts: `validation.md` (the test plan if any, and the results), `review.md` when a review ran, `summary.md` (intent, validation, risk; it becomes the merge request description) and `run.json`.
Exit criteria: the branch is pushed, the merge request is open with its summary, and the run record is complete.
The run ends at the merged change.
Validation against a running environment after the merge is outside the factory (`post-factory-validation.md`), and a failure there becomes a new ticket and a new run.

### Artifacts

One writer per name, as in `shaping-phase.md`: a session writes its own artifacts and the engine writes the rest.
Each write is a new immutable version, and the workflow carries references and never content.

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

A phase may not start until the artifacts its inputs name exist, and a pipeline that names a step whose inputs no earlier step produces is rejected at load.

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
Adding a `phase` field to each step, and checking the order, is how a pipeline file is held to this framework.

### What the framework asks of the engine

- Know the phase of each step, so the run page can show where a run is and a person can take over knowing what the phase owes.
- Check a pipeline's order and each step's inputs at load.
- Keep the task attributes in the run record and pass them to each session as read-only input.
- Treat a gate as part of its phase, so a send-back stays inside the phase.
- Cap every loop: reruns at a gate, rounds in shape, and the whole run's budget.

## Validation

- A pipeline-load test per phase rule: the phases appear in order, each step's inputs are produced earlier, and a mandatory gate cannot be removed by a `sensitivity` value.
- The mock stack (`scripts/stack.sh mock up`) runs a pipeline through all five phases with the fake harness, and the run record shows each phase's artifacts.
- Each artifact has a schema check at write time, and the store already refuses a write from the wrong writer.

## References

- `docs/system-design/shaping-phase.md`: investigate and shape for stage 1, and the artifact store.
- `docs/system-design/post-factory-validation.md`: where the run ends.
- `docs/system-design/shared-domain-locks.md`: the locks preflight and execute take.
- `docs/system-design/run-takeover.md`: a person stepping into a phase.
- `workspace-template/pipelines/`: the pipelines the table above maps.
- `ARCHITECTURE.md`: the planes these phases run across.

## Open Questions

- Does preflight include the lock request, or only the check that the locks exist, with the lock taken at the start of execute?
- Is `plan` its own workflow in shape or a section of `spec.md`?
  The `default` pipeline writes a plan and no spec, which suggests a plan is the smaller form.
- What is the full set of `sensitivity` levels, and which gates does each one add?
- Which part of execute is policy the pipeline states (test first for a `fix`) and which is left to the agent?
- Does a review in close need its own gate when `sensitivity` is high, or is the merge request review that gate?
- Should close open the merge request itself, as `open_mr` does today, or stop at a pushed branch and let a person open it?

## Out of Scope

- The inside of execute and close, which come next as their own designs.
- The agent roster and which definition runs which workflow.
- Pipelines for work that is not a ticket (a spike, a platform change).

## Rollout / Migration

1. Add `phase` to the step registry and show it on the run page, with no change to behaviour.
2. Add the pipeline-load checks, starting with the order of phases.
3. Add `preflight.json`, `execution.md` and `summary.md` as engine or session outputs, as their workflows are built.
4. Move the `default` pipeline onto named phases once execute and close have designs.
