---
status: draft
date: 2026-11-26
updated: 2026-11-26
issues: [67]
scope: [workflow, runner, workspace, web]
---

# Evidence based criteria, strict validation and derived confidence

## Problem

A plan's confidence today is a model self report, mapped to a number in `ticket_agent/activities.py` (`_CONFIDENCE`: high 0.9, medium 0.6, low 0.3).
The run page shows it for information and nothing gates on it.
A model that is wrong is as confident as one that is right, so the number cannot drive anything: not an automatic approval, not a stricter review, not a comparison between pipelines or models.
There is also no step that checks the finished work against what the ticket asked for.
The person at the merge request gate is the only validation, and they start from the diff, not from the ticket's criteria.

## Goals

- Every acceptance or validation criterion of a ticket becomes a record with an id, a text and a verdict of `met`, `not_met` or `unverified`.
- A verdict of `met` carries evidence a reader can check without the agent: a command and its output, a test name and its result, or a `file:line`.
- A strict validation step runs in a fresh Claude Code session that has not seen the execution transcript, and sets the verdicts.
- Confidence is derived from the verdicts and their evidence, and the model's own word is no longer an input.
- The criteria and verdicts are stored on the run, shown on the run page, and are part of the data a pipeline step can gate on.
- A skill in the AI workspace tells an agent how to cite evidence, so the format is taught once and reused by every pipeline.

## Non-Goals

- No build in this change: this is the design only.
- No automatic approval.
  A person still answers both gates until a later change lets a pipeline gate on the derived confidence.
- No LLM judge scoring free text without evidence.
  A verdict with no evidence is `unverified`, never `met`.
- No change to the tracker or code host ports, and no write of verdicts to the tracker.

## Architecture / Design

**Criteria.**
The spec round (today the `plan` step) lists the criteria it will be held to, each a short testable sentence.
They come from the ticket's acceptance criteria where it has them, plus any the planner adds, marked with their origin.
The list is stored on the run before `implement` starts and is passed unchanged to the later steps, so execution and validation read the same text.

**Evidence.**
An evidence item is one of three kinds.
`command`: the command, its exit code and the last lines of its output.
`test`: a test id and `passed` or `failed`, from a run the validator performed.
`code`: a `file:line` and the quoted line.
Evidence is recorded by the step that produced it, and the validator may only mark `met` when it holds an item of one of these kinds that it ran or read itself.

**Strict validation.**
A new pipeline step type `validate_criteria`, in the registry beside `validate` (see #73), starts a fresh session on the run's branch.
Its prompt holds the ticket, the criteria and the diff, and not the execution transcript or the plan's reasoning.
It runs the repo's checks, reads the code, and returns one verdict and its evidence per criterion.
It runs as a read-only agent (the `observer` profile) so it cannot change what it is judging.
A criterion it cannot check, for example one that needs a live environment, is `unverified` with a reason.

**Derived confidence.**
Confidence is a function of the verdicts, not a model output:
`met` criteria with evidence count 1, `unverified` count 0, `not_met` count 0, and the score is the weighted share, with `not_met` capping the score at `low`.
The function is a small pure module with a table of examples, so changing the weights is a reviewed edit with tests.
The plan's `confidence` field stays on the response for older runs and is shown as "self reported" when verdicts are absent.

**Run record and page.**
`RunView` gains `criteria: [{id, text, origin, verdict, evidence: [...]}]` and `confidence: {score, basis}` where `basis` says `evidence` or `self_reported`.
The run page shows a Criteria panel next to the merge request gate: one row per criterion with its verdict and a link or excerpt of its evidence.

**Skill.**
A `cite-evidence` skill in the workspace template names the three evidence kinds, the output format and the rule that "it should work" is not evidence.
Both the planner and the validator load it.

**Gating, later.**
Because the verdicts are data on the run, a pipeline step can later gate on them, for example `on_unmet: feedback` to send `not_met` criteria back to `implement` the way `validate` does.
That is a follow-up, so this spec only fixes the data shape.

## Judges

The `validate_criteria` step asks one closed question per criterion: given this criterion and this evidence, is it `met`, `not_met` or `unverified`.
The judge is the strict Claude validator described above, and it is the only judge in this design.
The factory assumes Claude for now, so no other judge model is built, trialled or evaluated here.

**Judge interface.**
The step calls the judge through a small interface: it receives the criterion text, the evidence items and the answer options, and returns a verdict, a `judge_id` and a version.
The interface exists so a cheaper first-pass judge can be added later without changing the step, the records or the run page.
The judge never creates evidence.
A `met` verdict still needs an evidence item of one of the three kinds.

**Deferred: a local decision model.**
A decision-only judge model, such as Jev, answers a closed question with a probability per option.
The official Jev is hosted by TypeSafe and its weights are not released, so it is not used.
Community open-weights reproductions exist, but their quality and licences are unchecked and the lab host's capacity for them is unknown.
This design reserves the slot and commits to none of it.
If it is picked up later, the first step is a shadow run beside the Claude validator, compared against the person's verdict at the merge request gate, before it affects any verdict.

**Records.**
Each criterion records the `judge_id` and version that set its verdict.
The stored criteria, evidence, verdicts and the person's verdict at the gate are the data a later eval, or a later judge, would be measured against.

## Validation

- Unit tests on the derived confidence: every verdict mix in the table, the cap on `not_met`, and that a `met` with no evidence is refused at the record boundary.
- Unit tests on the evidence parser for the validator's output: a malformed answer is `unverified` for every criterion and never `met`.
- Workflow tests with the Temporal test environment: criteria stored before `implement`, the validator job receives no transcript, a `not_met` run still reaches the gate with its panel data, and a run started before this change replays unchanged.
- Web tests for the Criteria panel and the "self reported" fallback.
- A mock stack check where the fake harness returns a mix of verdicts, so the panel and the score are exercised with no account.
- Unit tests on the judge interface: a `met` verdict with no evidence item is refused, and the record carries `judge_id` and version.
- A comparison run, on a live pass, of the derived score against a person's verdict on the same runs, to see whether the score predicts what the reviewer accepts.

## References

- `python/ticket_agent/activities.py` (`_CONFIDENCE`), `python/ticket_agent/workflows.py` (`TicketToMrWorkflow._execute`)
- `docs/system-design/targets.md` (the reviewed-file pattern the pipeline registry copies)
- ozzy2 operator repo (`cs-agent-lab-support`) `docs/factory-spike.md` (orchestrator and rounds: spec, decision ledger, execution, strict validation, merge)
- Jev, TypeSafe's decision-only judge, and its Langfuse and Braintrust integrations (vendor sources, not independently measured)
- `docs/system-design/sdlc/artifacts.md` (run records the eval set comes from)
- #67 (this spec), #73 (configurable pipelines and the `validate` step), #35 (CI watch), #26 (per step model and effort)

## Open Questions

- Do criteria and verdicts live in the Temporal run view only, or also in a ledger the workspace keeps for later study across runs?
- Should the validator be allowed to run the repo's full test suite, or only the tests the diff touches, given the cost and the shared machine?
- Does a `met` verdict backed only by a `code` item (a line read, nothing run) count the same as one backed by a passing test?
- Which weights separate a score a person can trust from one they cannot? This needs the comparison run above before it is fixed.

## Out of Scope

- Automatic approval and gating on the score.
- Cross-run analytics over verdicts, beyond what the run page shows.

## Rollout / Migration

The new fields default to empty, so a run started before the change keeps its self reported confidence and replays unchanged.
Ship the data shape and panel first, then the validator step as an opt-in pipeline entry, and only then consider using the score.
