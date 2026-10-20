---
name: verify-aiatm-sandbox
description: Prove the live profile works against the real GitHub sandbox repo and a real model - doctor-check the machine and the sandbox, run scripts/live-pass.sh from a clean sandbox to a clean sandbox, and compare what the app claims with what GitHub holds. Use after changing the GitHub backend, the live profile, the sandbox seed/reset/verify scripts, or the model wiring. Needs a GPU (or an Anthropic key) and the sandbox token, so it is for the owner's machine, and on any other machine only its doctor and its mock rehearsal run. Needs verify-aiatm-shared.
---

# verify-aiatm-sandbox

The mock profile proves the plumbing.
The live profile proves the same flow against real GitHub and a real model, on a sandbox repo that exists to be written to.
This skill wraps `scripts/live-pass.sh` and adds a doctor that refuses to start when the machine, the token or the sandbox is not safe to drive.
Read [verify-aiatm-shared](../verify-aiatm-shared/SKILL.md) first.

## When to use

- You changed the GitHub backend (`int-*` for GitHub), the live profile, the model wiring, or `scripts/seed-sandbox.sh`, `reset-sandbox.sh`, `verify-sandbox.sh`, `live-pass.sh`, `check-live.sh`.
- Before a release that touches what the agent does to a real repo.

Do not use it on a machine without a GPU (for the `ollama` model) or an `ANTHROPIC_API_KEY` (for the `anthropic` model).
There, run only the doctor and the rehearsal below, and say in the PR that a live pass was not run and why.

## Run

```bash
S=.claude/skills/verify-aiatm-shared/scripts
export AIATM_VERIFY_PROFILE=live
$S/run.sh sandbox script -- --ticket BUG-403            # a live pass on one ticket, then the stacks stop
$S/run.sh sandbox script -- --ticket BUG-404 --answer   # the vague ticket, with its questions answered
unset AIATM_VERIFY_PROFILE
.claude/skills/verify-aiatm-sandbox/doctor.sh           # read-only: is this machine and sandbox ready
$S/run.sh sandbox script -- --rehearse                  # the seed script against the mock service, no account
```

Flags of the live pass: `--ticket KEY|NUMBER` (repeatable), `--answer`, `--cancel`, `--allow-reset`, `--keep-stack`.
The live profile reads the owner's real env files from this checkout or the main checkout (`live-env.sh` exports only their paths) and never prints a value.

## What it covers

- The doctor: the env files exist, no stale env name is set, no OAuth token, the model is usable, the live copy's ports are free, the sandbox repo is readable and writable, and `reset-sandbox.sh --dry-run` says the sandbox is clean.
- The live pass: a reset to a clean sandbox, the live stack up, `check-live.sh` per ticket (the run through the product's own API, both gates, each step compared with GitHub), `verify-sandbox.sh` before and after, and a reset again.
- The rehearsal: `seed-sandbox.sh` twice against the mock service, the second changing nothing. `verify-sandbox.sh` and `reset-sandbox.sh` need the issue timeline and the branch listing, which the mock does not serve, so only the live pass runs them.

The map is in [features/README.md](features/README.md).

## Safety

- The doctor refuses a sandbox that holds someone else's leftovers (an open agent pull request, an `agent/*` branch, a comment of the agent) unless `--allow-reset`, because the pass resets the sandbox and a reset deletes them.
- Writes go only to the repo named by `AIATM_GITHUB_REPO`.
- It never stops a stack it did not start: the live stack is recorded in `owned.env` with `profile=live`, and `cleanup.sh` stops it only then.
- The verifier never runs a live pass unprompted: do not add it to a loop, a hook or CI.

## Evidence

`$AIATM_VERIFY_EVIDENCE_DIR/sandbox/<run-id>/transcript.log`, redacted: the before and after state of each ticket as GitHub holds it, and every comparison.
Use `gh-axi issue view <n>` and `gh-axi pr view <n>` as an independent second view of the same facts.
In a PR the proof is the before and after state of each ticket as GitHub holds it, pasted from the transcript, or a statement that no live pass ran and why, see [reporting-evidence.md](../verify-aiatm-shared/reporting-evidence.md).
