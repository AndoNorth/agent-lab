---
name: verify-sfct-sandbox
description: Prove the live profile works against the real GitHub sandbox repo and a real model - doctor-check the machine and the sandbox, run scripts/live-pass.sh from a clean sandbox to a clean sandbox, and compare what the app claims with what GitHub holds. Use after changing the GitHub backend, the live profile, the sandbox seed/reset/verify scripts, or the model wiring. Needs a GPU, or an Anthropic key, or with --stand-in the owner's own Claude token pasted on a Start page, and the sandbox token, so it is for the owner's machine, and on any other machine only its doctor and its mock rehearsal run. Needs verify-sfct-shared.
---

# verify-sfct-sandbox

The mock profile proves the plumbing.
The live profile proves the same flow against real GitHub and a real model, on a sandbox repo that exists to be written to.
This skill wraps `scripts/live-pass.sh` and adds a doctor that refuses to start when the machine, the token or the sandbox is not safe to drive.
Read [verify-sfct-shared](../verify-sfct-shared/SKILL.md) first.

## When to use

- You changed the GitHub backend (`int-*` for GitHub), the live profile, the model wiring, or `scripts/seed-sandbox.sh`, `reset-sandbox.sh`, `verify-sandbox.sh`, `live-pass.sh`, `check-live.sh`.
- Before a release that touches what the agent does to a real repo.

Do not use it on a machine without a GPU (for the `ollama` model), without an `ANTHROPIC_API_KEY` (for the `anthropic` model) and without a person to paste their own Claude token (the `--stand-in` route below).
There, run only the doctor and the rehearsal below, and say in the PR that a live pass was not run and why.

## Run

```bash
S=.claude/skills/verify-sfct-shared/scripts
export SFCT_VERIFY_PROFILE=live
$S/run.sh sandbox script -- --ticket BUG-403            # a live pass on one ticket, then the stacks stop
$S/run.sh sandbox script -- --ticket BUG-404 --answer   # the vague ticket, with its questions answered
$S/run.sh sandbox script -- --stand-in --ticket BUG-403 # no GPU: the real claude on the stand-in host, with a token pasted on the Start page
unset SFCT_VERIFY_PROFILE
.claude/skills/verify-sfct-sandbox/doctor.sh           # read-only: is this machine and sandbox ready
$S/run.sh sandbox script -- --rehearse                  # the seed script against the mock service, no account
```

Flags of the live pass: `--ticket KEY|NUMBER` (repeatable), `--answer`, `--cancel`, `--allow-reset`, `--keep-stack`, and `--stand-in [--run ID | --claude-token-file FILE]`.

`--stand-in` is the route for a machine with no GPU.
The stand-in dispatch host runs the runner image's real `claude`, the models are Claude ones (`anthropic/claude-haiku-5-5` by default, with no Ollama), and the run spends the Claude token of the person who starts it.
The pass starts the web app of the isolated copy, prints its Start page and waits: the person pastes their token there, picks the ticket, Haiku 5.5, low effort and the 200k preset, and starts the run (a hand-off in a browser for anyone driving this as an agent).
It then runs `check-live.sh --run`, which approves the plan and makes every comparison against GitHub, `check-token-leak.sh --run --finish`, which approves the merge request and searches every place for the token, including the real pull requests and the ticket's comments, and `check-live.sh --run` again for what follows the approval.
`--run ID` names a run the person already started.
`--claude-token-file FILE` starts the run itself with the token in a mode-0600 file (a `CLAUDE_SUB_TOKEN=` line, never printed), the way the Start page does, so nobody waits at a browser.
Use Sonnet 5.5 at medium effort at most once, only after Haiku missed an acceptance check, and never Opus.
The doctor takes `--stand-in` as well: the stand-in host checks replace the Ollama and GPU ones, and a Claude subscription token in the shell is still refused.
The live profile reads the owner's real env files from this checkout or the main checkout (`live-env.sh` exports only their paths) and never prints a value.

## What it covers

- The doctor (with `--stand-in`, ssh-keygen and the web app's dependencies replace the Ollama and GPU checks): the env files exist, no stale env name is set, no OAuth token, the model is usable, the live copy's ports are free, the sandbox repo is readable and writable, and `reset-sandbox.sh --dry-run` says the sandbox is clean.
- The live pass: a reset to a clean sandbox, the live stack up, `check-live.sh` per ticket (the run through the product's own API, both gates, each step compared with GitHub), `verify-sandbox.sh` before and after, the pass's unfinished run cancelled when a check failed, and a reset again.
- The dogfood pass: `scripts/doctor-dogfood.sh`, then `live-pass.sh --dogfood --ticket N` on `AndoNorth/agent-lab` with the owner's tokens (see dev-env-setup.md, "Dogfood"); `live-pass.sh --dogfood --rehearse` runs it on the mock profile with the local code host seeded from HEAD.
- The rehearsal: `seed-sandbox.sh` twice against the mock service, the second changing nothing. `verify-sandbox.sh` and `reset-sandbox.sh` need the issue timeline and the branch listing, which the mock does not serve, so only the live pass runs them.

The map is in [features/README.md](features/README.md).

## Safety

- The doctor refuses a sandbox that holds someone else's leftovers (an open agent pull request, an `agent/*` branch, a comment of the agent) unless `--allow-reset`, because the pass resets the sandbox and a reset deletes them.
- Writes go only to the repo named by `SFCT_GITHUB_REPO`.
- It never stops a stack it did not start: the live stack is recorded in `owned.env` with `profile=live`, and `cleanup.sh` stops it only then.
- The verifier never runs a live pass unprompted: do not add it to a loop, a hook or CI.

## Evidence

`$SFCT_VERIFY_EVIDENCE_DIR/sandbox/<run-id>/transcript.log`, redacted: the before and after state of each ticket as GitHub holds it, and every comparison.
Use `gh-axi issue view <n>` and `gh-axi pr view <n>` as an independent second view of the same facts.
In a PR the proof is the before and after state of each ticket as GitHub holds it, pasted from the transcript, or a statement that no live pass ran and why, see [reporting-evidence.md](../verify-sfct-shared/reporting-evidence.md).
