---
name: verify-aiatm-guardrails
description: Prove the agent's guardrails hold - env names, no git token in the harness, no Claude subscription, the token budget, pause and resume, retries, the shared inference limit, the worker going offline, and the run-start cap - on the isolated mock stack. Use after changing the budget, the retry code, the inference gateway, the runner's environment or guard, the Dev drawer, or any environment variable name. Wraps scripts/check-env-names.sh, the guardrail unit tests and scripts/check-guardrails.sh. Needs verify-aiatm-shared.
---

# verify-aiatm-guardrails

The agent is allowed to spend tokens and push branches only inside limits.
This skill proves the limits, from the cheapest proof to the slowest, on the isolated copy.
Read [verify-aiatm-shared](../verify-aiatm-shared/SKILL.md) first.

## When to use

- You changed the budget or token accounting, the retry or error code, the gateway, the Dev drawer, the worker's polling, or the run-start cap.
- You changed the runner's environment, its guard, or the credential handling.
- You added or renamed an environment variable: `check-env-names.sh` is part of this.

## Run

```bash
S=.claude/skills/verify-aiatm-shared/scripts
$S/run.sh guardrails                              # all three layers, about 5 to 6 minutes
$S/run.sh guardrails script -- --quick            # env names and unit tests only, no stack, under a minute
$S/run.sh guardrails script -- --skip-offline     # leave out the worker-offline section
```

It takes about 5 minutes, so run it in the background when you can and read the transcript after.
It stops the worker of this copy and starts it again, and re-brings the stack up with a different cap near the end.

## What it covers

1. `scripts/check-env-names.sh`: every variable this repo introduces is `AIATM_*`, and nothing outside the deploy script assigns `GITHUB_TOKEN` or `GITLAB_TOKEN`.
2. Unit tests: the harness environment and workspace hold no token or remote, the credential is passed inline and never written to the publish config, the runner's guard refuses a subscription token, the trace, the budget and the guardrail rules.
3. `scripts/check-guardrails.sh` on the stack: budget, pause and resume, retries, the shared inference limit, Dev reset, the worker offline, the run-start cap.

The map is in [features/README.md](features/README.md).

## Evidence

`$AIATM_VERIFY_EVIDENCE_DIR/guardrails/<run-id>/transcript.log` holds the output of each layer, redacted, including every `PASS` and `FAIL` line of `check-guardrails.sh`.
On a failure `logs/` holds the container logs.
In a PR the proof is the `PASS` line of each guardrail the change touched and the `run: guardrails PASS` line, pasted from the transcript, see [reporting-evidence.md](../verify-aiatm-shared/reporting-evidence.md).

## When it fails

The failing line names the guardrail and the value it expected.
A failure in the cap section after a long run is often an earlier run: the check reads how many runs the last hour holds.
Do not weaken a limit to make the check pass.
