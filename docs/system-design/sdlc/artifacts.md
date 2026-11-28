---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: [68, 73]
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
| Shape | `investigation.md`, `preflight.json`; `answers.vN.json`, `decisions.json` and `feedback.vN.json` on later rounds; `.factory/in-flight.json` (staged, read only) | `decisions.json`, `spec.md`, `plan.md` when a plan is written |
| Execute | `spec.md` (its `factory` block), `plan.md` when written, `preflight.json` for the base commit | the change (a branch in git, not a store artifact), `execution.md`, the trace |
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
A step whose agent cannot read an artifact it names, for example a read only session that must write a file, is refused at load.

## The artifact store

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

## Run record and learning data

The artifact store is the run record: its root is `<state dir>/runs/<run id>/`, mounted read and write into the runner, and at run end the worker writes `run.json` there as the last engine artifact.
No second copy is made, and a run's directory is never deleted by the runner's own job cleanup.
The state directory is `/opt/agent-lab/workspace-state/` on the lab host: a sibling of the workspace, never inside it, because `deploy-workspace.sh` deletes files that exist only on the host and the dispatcher snapshots the workspace with `git add -A`.
Version one records, per run: rounds used, decisions opened, the share of decisions where the person kept the agent's recommendation, spec revisions requested, time spent at each gate, tokens per step and the final outcome.
Analysis is not built here: the data comes first, and the first use is a person reading it to tune the prompts.

## Security

Artifacts are model output and may be shaped by an injected ticket, so the UI renders them as text and sanitised markdown, the store caps names, sizes and counts, and the runner redacts the run token before anything is stored.
Scanning for the run token before commit (#103) applies to the execution stage, and the artifact redaction here is a separate, narrower rule.

## Open Questions

- Should a step's `reads` be staged into the session's checkout as files, as `.factory/in-flight.json` is today, or fetched on demand?
- Do the proposed artifacts (`preflight.json`, `plan.md`, `execution.md`, `validation.md`, `review.md`, `summary.md`) need a schema before their workflows are built?
