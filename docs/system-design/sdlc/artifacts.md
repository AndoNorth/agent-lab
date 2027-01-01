---
status: draft
date: 2026-11-28
updated: 2026-12-31
issues: [68, 73, 194]
scope: [artifacts, runner, workflow]
---

# Artifacts and the artifact store

Every phase reads artifacts from earlier phases and writes its own, and the artifact store is where they live.
This page is the one place that says what each artifact is, who writes it, and which phases read and write it.
The framework is in [README.md](README.md), and a pipeline links here for the inputs and outputs of its steps.

## What a phase reads and writes

| Phase | Reads (inputs) | Writes (outputs) |
| ----- | -------------- | ---------------- |
| Preflight | the ticket from the tracker (not a store artifact) | `preflight.json` |
| Investigate | `preflight.json`; `feedback.vN.json` on a rerun | `investigation.md` |
| Shape | `investigation.md`, `preflight.json`; `answers.vN.json`, `decisions.json` and `feedback.vN.json` on later rounds; `.factory/in-flight.json` (staged, read only) | `decisions.json`, `spec.json` and `figures/` (proposed), `spec.md`, `plan.md` when a plan is written |
| Execute | `spec.json` when written, else `spec.md` (its `factory` block), `plan.md` when written, `preflight.json` for the base commit | the change (a branch in git, not a store artifact), `execution.md`, the trace, `workspace-events.json` when a job met a refusal |
| Close | `spec.md`, `execution.md`, the branch | `validation.md`, `review.md` when a review ran, `summary.md`, `run.json` |

A phase may not start until the artifacts it reads exist, and the engine checks that at run time as well as at load.
A phase never reads an artifact that no earlier phase writes.

## Rules

One writer per name: a session writes its own artifacts and the engine writes the rest.
Each write is a new immutable version, and the workflow carries references and never content.
Required artifacts have a JSON Schema, or a front matter schema for a markdown file, in this repo.
A team may add artifacts under its own prefix, such as `team-frontend/visual-diff.json`, which the store keeps and shows and the engine never reads.

## The artifacts

| Artifact | Phase | Writer | State | Content |
| -------- | ----- | ------ | ----- | ------- |
| `baseline.json` | baseline | engine | built | The target's `verify` commands run on the pinned `base_sha` with no model: per command the exit code, result, duration and output tail, and a `complete` or `incomplete` status ([targets.md](../targets.md#baseline-of-the-base-commit)). |
| `preflight.json` | preflight | engine | proposed | The ticket as read, the pinned `base_sha`, the checks and their results. |
| `investigation.md` | investigate | session | designed | Findings with `file:line` citations, the task's `tag` and `size`, candidate directions, what is unknown. |
| `feedback.vN.json` | investigate, shape | engine | designed | The free text and size override a person gave at the investigation or spec gate, read by the session that reruns. |
| `decisions.json` | shape | session | designed | The decisions to make, each with options, trade-offs and a recommendation, and the ones already closed. The speccing session design adds each decision's tier, ratings, rank, reason and citation ([speccing-session.md](../speccing-session.md)). |
| `answers.vN.json` | shape | engine | designed | A person's answers to one decisions round. |
| `spec.json` | shape | engine | built (schema, cut and gate read; the shaper's writer is piece 3) | The spec as one checked contract: template, destination, figures, decisions with their tiers, requirements, scope and the `factory` block. Each round writes a new version with its `parent`, and approval pins one. Written by the engine from the shaper's output, see [speccing-session.md](../speccing-session.md#the-specjson-contract). |
| `figures/*.drawio`, `figures/*.drawio.svg` | shape | session (source), engine (image) | proposed | The spec's diagrams, each a pair kept with the run's other artifacts and staged into the session's workspace as `.factory/` files are. The shaper writes the draw.io source, the engine exports the image, and `spec.json` names the pair. |
| `spec.md` | shape | session | designed | The spec, with a `factory` block that names the domains, profile and needs execute uses. The session writes it today. Proposed: the engine becomes its writer and renders it from `spec.json`, and the session writes it only for runs already in flight. |
| `plan.md` | shape | session | proposed | The ordered tasks for execute, when a plan is written. |
| `execution.md` | execute | session | proposed | What was built, what was checked, what is left. |
| `validation.md` | close | session | proposed | The test plan if any, and the results. |
| `review.md` | close | session | proposed | The findings of a review, when one ran. |
| `summary.md` | close | session | proposed | Intent, validation and risk. It becomes the merge request description. |
| `run.json` | close | engine | designed | Base SHA, engine version, the workspace build (layer, source commit, tool inventory), the target id, steps with the agent each names, their start, duration, attempts, tokens, cost and error, the feedback or answers that started each rerun, rounds, gate actions and who took them, tokens, outcome, and when the record was written. Indexed by the metrics database. |
| `workspace-events.json` | execute | engine | built | Example refusals of the run, the first three per rule from each harness job, each with the job, step, the refused input and the refusal's text. The worker writes a new version after each job that met a refusal. It counts none: refusals are counted in each job's `tool_use` map. Read by the metrics API. |

## Declaring inputs and outputs in a pipeline

This is proposed, and nothing reads it yet.
Each step in a pipeline lists the artifacts it reads and writes, by the names in the table above, so a person reading the pipeline sees what a step needs and the validator can check it.

```yaml
- type: shape
  phase: shape
  agent: shaper
  reads: [investigation.md, preflight.json]
  writes: [decisions.json, spec.md]
```

The validator checks that every `reads` name is written by an earlier step, that every `writes` name belongs to the step's phase or carries the team prefix, that a required artifact is written by exactly one step, and that no step writes a name another writer owns.
A step whose agent cannot read an artifact it names is refused at load.
A shape or investigate session cannot change the checkout, but it writes its artifacts as files into `.factory/out/`, the one folder it may write, and the engine reads and checks them there. A repair turn names only the files that failed.

## The artifact store

Placeholder. A run's artifacts live in a store on the runner, keyed by run id, and the store is the run record.
It keeps every version, records who wrote it, refuses a write from the wrong writer, redacts the run token and caps sizes.
The workflow carries references to artifacts and never their content.
The detailed design (layout, read API, retention, security) is in [the earlier stage 1 design](../../archive/stage-1-shaping-design.md).

## Open Questions

- Should a step's `reads` be staged into the session's checkout as files, as `.factory/in-flight.json` is today, or fetched on demand?
- Do the proposed artifacts (`preflight.json`, `plan.md`, `execution.md`, `validation.md`, `review.md`, `summary.md`) need a schema before their workflows are built?
