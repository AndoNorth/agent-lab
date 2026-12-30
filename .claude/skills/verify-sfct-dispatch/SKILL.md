---
name: verify-sfct-dispatch
description: Prove a run works through the hc_dispatch harness on the isolated mock stack, against a stand-in dispatch host (sshd, git, hc and a fake claude in a container) - pairing, Preflight, plan and implement dispatched to the host, the result copied back, the merge request opened, the sandbox and session gone afterwards, the run token nowhere, and the run page's steps in a real browser. Use after changing hc_dispatch.py, python/dispatch_host/, the dispatch compose profile, the run token path or the workspace template's preflight. Needs no account and no Claude token. Needs verify-sfct-shared.
---

# verify-sfct-dispatch

A run normally dispatches its agent to a lab host over ssh with `hc`, which needs an ssh-reachable machine, a git copy of the AI workspace and a per-run Claude token.
This skill runs that path on the isolated mock stack against a container that stands in for the host, so nothing outside the repo and the evidence directory is touched.
Read [verify-sfct-shared](../verify-sfct-shared/SKILL.md) first, its "The stand-in dispatch host" section says what the container is.

## When to use

- You changed `python/agent_runner/harness/hc_dispatch.py`, `python/dispatch_host/`, the `dispatch-host` service or target, or `scripts/stack.sh`'s dispatch settings.
- You changed how the run token is redeemed, staged or scrubbed.
- You changed `workspace-template/.claude/preflight.sh`, which the stand-in runs for real.

It proves the dispatch plumbing, not a model: the fake `claude` has no model, so plan quality and the agent's own tool use stay with the live profile.

## Run

```bash
S=.claude/skills/verify-sfct-shared/scripts
$S/run.sh dispatch                 # both drivers, about 3 minutes cold
$S/run.sh dispatch script          # no browser: the run, the host afterwards, the token leak check
$S/run.sh dispatch playwright      # the Start page with a dummy token, and the run page's steps
$S/launch.sh --dispatch && $S/doctor.sh   # only the stack, and the doctor naming the stand-in
```

`prepare.sh` starts the copy with `launch.sh --dispatch --web`, which recreates the agent-runner, wrapper and worker (they all read `SFCT_HARNESS`) and creates the host, if the copy ran the fake harness before.
Run another domain afterwards and `launch.sh` puts the fake harness back and removes the host.
The browser driver needs the one-time `$S/setup.sh`, as the web domain does.

## What it covers

`verify.sh`, on the copy with the host:

- the host's workspace is its own git copy of `workspace-template/`, with no sandbox yet, and the host's clone is at this checkout's HEAD
- a run started with a dummy token through the secret handle: Preflight done, the fake claude's plan on the gate, the model the run asked for on the plan step, then after approval the implement step done, an `Edit` call in the trace, the merge request open from the agent's branch, and the edit on that branch in the bare repo
- `hc` on the runner is paired with the stand-in
- the first run's workspace is pinned at a build of the clone's HEAD, as its first job builds it
- the clone then gets a new commit that adds a file the layer lays in, and a second run, started and held at its plan gate, builds the new HEAD: its pin is new and holds the file, and the first run's pin, build and files are unchanged
- after the runs: no sandbox directory, worktree, run branch or hc session on the host, the host's copy clean at the build of the clone's latest HEAD, the dummy token in no file of the host, and `workspace-template/` in this checkout unchanged
- `scripts/check-token-leak.sh` passes with the hc harness, and also searches the host's files

`verify.spec.ts`, in a real browser: the Start page takes a ticket, a budget, a model, an effort and a token in a password field. The run page lists Preflight and Plan, stops at the plan gate with the fake claude's plan, and after Approve lists Implement with the model, and stops at the merge request gate. The API agrees at each step.

The map is in [features/README.md](features/README.md).

## Evidence

`$SFCT_VERIFY_EVIDENCE_DIR/dispatch/<run-id>/` as for every domain: `transcript.log`, `summary.json`, `screenshots/`, `data/`, the Playwright trace, and `logs/` on a failure.
On a failure read the `dispatch-host` and `agent-runner` logs first: the runner names the dispatch step that failed, and the host's sshd and `hc` errors are in its own log.

## When it fails

- `hc machine add failed` or `Permission denied (publickey)`: the key in the evidence directory and the one the host accepts differ. Run `cleanup.sh`, then `launch.sh --dispatch` again.
- `Host key verification failed` after the host container was removed: it has new host keys the runner does not trust. Run `cleanup.sh`, then `launch.sh --dispatch` again, which recreates the runner too.
- `template repo lock busy`: a run died holding the host's lock. Remove the host (`launch.sh` without `--dispatch`) and start again.
- `the stand-in's clone is at this checkout's HEAD` fails: a commit landed after the host was launched, so its clone is older. Run `cleanup.sh`, then `launch.sh --dispatch` again.
- A step fails only here: the stand-in is the thing that differs from a lab host, so compare what `python/dispatch_host/` gives the session with what the workspace needs.
