---
name: verify-aiatm-workflow
description: Prove the ticket-to-MR system works end to end through n8n, Temporal and the worker on the isolated mock stack, then again on the file tracker and local code host. Use after changing the run workflow, a Temporal activity, the wrapper, an api-* or int-llm-plan workflow, the planner, the trace, or the local backends. Wraps scripts/check-ticket-agent.sh and scripts/check-local-backends.sh. Needs verify-aiatm-shared.
---

# verify-aiatm-workflow

A run goes from a ticket to a plan, a human approval, an implementation, a pull request and a human review, across n8n, Temporal and the worker.
This skill runs the repository's two end-to-end checks on the isolated copy, so no model, network or account is needed.
Read [verify-aiatm-shared](../verify-aiatm-shared/SKILL.md) first.

## When to use

- You changed `python/ticket_agent`, `python/runner`, a workflow in `workflows/`, the wrapper, or the stack files.
- You changed the local backends or the ticket file format.

## Run

```bash
S=.claude/skills/verify-aiatm-shared/scripts
$S/run.sh workflow                          # both checks, about 2 to 3 minutes
$S/run.sh workflow script -- --skip-local   # skip the file tracker and local code host check
$S/run.sh workflow script -- --codehost gitlab   # the mixed run: GitHub tracker, GitLab code host, no local check
$S/run.sh workflow script -- --skip-jira    # skip the JIRA tracker check
```

The second and third checks switch the copy to the file tracker and local code host, then to the JIRA tracker, which recreates its Temporal volume each time.
`launch.sh --backends` does the switch, and a later `run.sh` for another domain switches back.

## What it covers

- `check-ticket-agent.sh` on the mock tracker and code host: the web-facing workflows, the plan call, a run through both human gates with a rejection and a change request, clarifying questions (including a worker restart and the round cap), the tool-call trace of the implement step, cancelling, a flaky merge request step, a run that fails and restarts from its failed step, and a cancelled one.
- The same check with `--codehost gitlab`: one merge request on the mock GitLab after a change request, one rework note updated in place, and the Tracker and MR check showing the pipeline's status as `ci`.
- `check-local-backends.sh` on the file tracker and local code host: a ticket added to the file by hand appears on Start, and a run ends COMPLETED with the status written in the file, a comment in it and an MR record whose branch holds the commit.
- `check-jira-tracker.sh` on the JIRA tracker (a fake `acli` over the mock JIRA) and the GitHub code host: only labelled tickets are listed, a run ends COMPLETED with its tracker writes recorded as skipped, the run view and the Tracker and MR check say read-only, a ticket without the label cannot be run, and the mock JIRA is unchanged byte for byte.

The map is in [features/README.md](features/README.md).

## Evidence

`$AIATM_VERIFY_EVIDENCE_DIR/workflow/<run-id>/transcript.log` holds the output of both checks, redacted.
On a failure `logs/` holds the last 80 lines of every container of the copy, which is where the worker's and the wrapper's errors are.
In a PR the proof is the `PASS` lines of the sections the change touched and the `run: workflow PASS` line, pasted from the transcript, see [reporting-evidence.md](../verify-aiatm-shared/reporting-evidence.md).

## When it fails

The check names the step and the value it expected.
Read the matching container log in `logs/` before changing the check.
Do not run it against a stack you did not start: `launch.sh` refuses.
