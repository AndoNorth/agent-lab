---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, pipeline, artifacts]
---

# The workflow runs the pipeline's step list

## Problem

A team edits `pipelines/*.yaml` in its AI workspace and expects the run to change.
It does not, apart from switching a few optional phases on and off.
The wrapper reads the pipeline, turns its optional steps into four flags (`preflight`, `prepare`, `investigate`, `shape`), and refuses any pipeline whose other steps are not exactly the built-in list (`Pipeline.runnable()` in `python/pipelines.py`).
`TicketToMrWorkflow._execute` then runs a fixed order that no file can change.
The `agent:` and `may_ask:` settings on a step are parsed and never read.
So the workspace cannot choose which agent runs a step, add a step, or reorder steps, which is what the [SDLC framework](sdlc/README.md) promises a team.
This document is the engine side of that promise: how the one Temporal workflow runs a step list it is given.
The framework says what a team may change, and this page says how the workflow makes the change take effect.

## Goals

- The workflow runs the steps of the chosen pipeline, in the order the file gives, and no other steps.
- A step's `agent:` names the agent definition the session runs as, and `may_ask:` controls whether the step may return questions.
- Each step type is one handler in one registry, so adding a step type is a code change in one place.
- A pipeline is refused at load when a step's required inputs are not produced by an earlier step.
- Runs already in flight keep their current behaviour when the engine is updated.
- `default` and `shaped` keep running unchanged, and the mock stack proves it.

## Non-Goals

- New step types.
  This change moves the existing ones behind a registry.
- The workspace validator and the `phase`, `reads` and `writes` fields, which [sdlc/README.md](sdlc/README.md) and [sdlc/artifacts.md](sdlc/artifacts.md) design.
  This change only needs the minimum ordering check below.
- Several Temporal workflows.
  One workflow that interprets a list is enough, and a second workflow type buys nothing until a step needs its own retry or timeout shape.
- Changing a gate's rules or adding loop caps.
  Those stay with the framework.

## Architecture / Design

### How a run works today

![Pipeline run](../diagrams/04-pipeline-run.drawio.svg)

1. The Start page posts a ticket and a pipeline id to the wrapper through n8n.
2. The wrapper loads the pipeline, refuses it if it is not `runnable()`, derives the four flags, and starts `TicketToMrWorkflow` with the pipeline and the flags as input.
3. `_execute` runs `fetch_ticket`, then each flagged phase, then the plan loop (or the approved spec in its place), `implement`, `open_mr`, `review_mr` and `comment`.
4. Every model step is a runner job: the worker starts it, polls it every 3 s and heartbeats Temporal.
5. A gate is a `wait_condition` on the workflow. The person's action arrives as a Temporal update through n8n and the wrapper, and the wait ends.

Artifacts pass in two ways today.
The runner's artifact store holds `investigation.md`, `decisions.json`, `answers.json` and `spec.md`, each versioned with one writer, and the runner stages the ones a later session needs into its workspace.
Everything else, such as the plan text, the ticket and the branch name, lives in the workflow's memory and in Temporal history.

### What changes

The workflow receives the pipeline as plain data already (`RunInput.pipeline`).
It stops branching on the four flags and iterates that list instead.

```python
for step in pipeline.steps:
    await HANDLERS[step.type](self, step, ctx)   # ctx: ticket, target, run id
```

- **Registry.** `HANDLERS` maps a step type to the method that runs it. The methods that exist today (`_investigate`, `_shape`, the plan loop, `implement`, the merge request steps) become the entries, with their behaviour unchanged.
- **Determinism.** The step list is workflow input, fixed when the run starts, so replay reads the same list. A later edit to the workspace file does not change a run in flight.
- **Compatibility.** The new loop is guarded with `workflow.patched("pipeline-driven")`. A run that started before the change replays the old path.
- **`agent:`.** The step passes its agent name in the runner job request. The harness starts the session as that agent definition from the workspace's `.claude/agents/`. How `claude -p` selects it is an open question below.
- **`may_ask:`.** The step passes it as the existing `allow` argument of the question loop, so a step that may not ask never returns questions.
- **Load check.** Each step type declares what it needs from earlier steps (a plan or a spec before `implement`, an implementation before `open_mr`), and `Pipeline.runnable()` becomes a check of those needs in place of the exact list. The mandatory gates stay in the handlers, so a pipeline cannot remove `approve_mr`.

### How artifacts pass between steps

Steps hand each other names, not content.
A step writes its outputs to the store under its own name, and the next step's runner job stages the inputs it needs by name.
The plan text moves from workflow memory into a `plan.md` artifact, so it survives the run, shows on the run page like the others, and a rerun reads it from the store instead of from history.
[sdlc/artifacts.md](sdlc/artifacts.md) lists every artifact, its single writer and its phase.
The workflow's own memory keeps only control state: where the run is, which gate it waits at, and how many rounds it has done.

### Worked examples per phase

The ticket in each example is the same: "Add a retry to the export job", on the mock stack with the `shaped` pipeline.
"Today" is what the code does on origin/main.
"Designed" is not built, and comes from the phase pages under [sdlc/](sdlc/README.md).

| Phase | Today | Designed |
| ----- | ----- | -------- |
| Preflight | `fetch_ticket` reads the ticket. `prepare`, when the pipeline lists it, pins the commit from the mirror, and later steps check their base against it. `preflight` runs `.claude/preflight.sh worker` only with the `hc_dispatch` harness and is reported as skipped otherwise. Output is `PASS`, `WARN` and `FAIL` lines. | `preflight.json` as an artifact, holding the pinned commit and the check results. |
| Investigate | A read-only session writes `investigation.md` with the base commit in its front matter. The run waits at `approve_investigation`. The person approves, or sends it back with feedback and the session reruns as version 2. | Sets `tag` and `size`, which later phases read. |
| Shape | A read-only session writes `decisions.json`, for example one decision "retry policy" with options "fixed delay" and "exponential backoff" and one marked recommended. The person answers in the run page, for up to 3 rounds. The session then writes `spec.md` with a `factory` block (domains, profile, needs). The person approves the spec at `approve_spec`, and the spec stands in for the plan. | `plan.md` when the spec is large. The size attribute decides whether a plan is written. |
| Execute | `implement` runs one runner job. It clones the branch, runs the agent in a workspace with no git remote, scans staged files for secrets, commits with a `Job-Id` trailer and pushes. With the fake harness a `sim:large` ticket commits half and stops as `interrupted`, and the next job finishes. | `execution.md` with what was done and what was skipped. The workflow reads `agent:` and `may_ask:` from the step. |
| Close | `open_mr` opens the merge request through n8n or the local backend. `watch_ci` runs only when `SFCT_CI_WAIT_S` is above 0. `review_mr` waits at `approve_mr`, and `request_changes` sends feedback into another implement round. `comment` posts on the ticket. | `validation.md` and `summary.md`, and a `validate_criteria` step ([evidence-scoring.md](evidence-scoring.md)) before the merge request gate. |

## Validation

- Replay tests: a recorded history of a `default` run and of a `shaped` run replays against the new workflow with the patch on and off.
- Pipeline load tests, one per rule: a step whose needs are not met, an unknown agent name, a missing mandatory gate. Each uses a file that breaks only that rule.
- A pipeline whose step order differs from the built-in one runs on the mock stack with the fake harness, for example a `shaped` variant without `comment`.
  A variant that puts `investigate` before `fetch_ticket` is refused at load.
- `verify-sfct-workflow` keeps proving the ticket-to-merge-request run end to end for both bundled pipelines.

## References

- `python/pipelines.py`: `STEP_TYPES`, `BUILT_IN_FLOW`, `OPTIONAL_STEPS` and `Pipeline.runnable()`.
- `python/ticket_agent/service.py`: where the flags are derived and a non-runnable pipeline is refused.
- `python/ticket_agent/workflows.py`: `_execute` and `act`.
- `workspace-template/pipelines/`: `default.yaml`, `shaped.yaml`, `investigate-first.yaml`, `spec-only.yaml`.
- [sdlc/README.md](sdlc/README.md), [sdlc/artifacts.md](sdlc/artifacts.md): the framework and the artifact list this builds on.
- [../glossary.md](../glossary.md): terms used here.

## Open Questions

- How does the harness start a session as a named agent: a `claude -p` flag, or by naming the agent in the prompt?
  The `hc_dispatch` command line has no such flag today.
- Does the `claude_code` harness, which has no workspace worktree, see the AI workspace's `.claude/` at all, or only the target repository's?
  `agent:` is useless there until that is settled.
- Should the pipeline stay frozen in workflow input, or be re-read at each phase?
  Frozen is deterministic, and re-reading lets a fix to the workspace reach a run in flight.
- Where do plan rejection and merge request rework get a cap, in the handler or in the pipeline file?

## Out of Scope

- The `phase`, `reads` and `writes` fields and the validator command, which are the next step after this one.
- A pipeline picker that shows each pipeline's steps on the Start page.

## Rollout / Migration

1. Add the registry and the loop behind `workflow.patched("pipeline-driven")`, with both bundled pipelines producing the same step rows as before.
2. Move the plan text into the `plan.md` artifact.
3. Pass `agent:` and `may_ask:` through, once the first two open questions are answered.
4. Replace `runnable()` with the needs check and drop the four flags.
