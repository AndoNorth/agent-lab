---
name: verify-sfct-dispatch
description: Prove a run works through the hc_dispatch harness on the isolated mock stack, against a stand-in dispatch host (sshd, git, hc and a fake claude in a container) - pairing, Preflight, plan and implement dispatched to the host, the result copied back, the merge request opened, the sandbox and session gone afterwards, the run token nowhere, and the run page's steps in a real browser. Use after changing hc_dispatch.py, python/dispatch_host/, the dispatch compose profile, the run token path or the workspace template's preflight. Needs no account and no Claude token. Its --real-claude option puts the runner image's claude on the stand-in instead and runs one real session with a Claude token you paste, then checks the token is nowhere. Its --bash-sandbox option runs that claude against a scripted API with no token, to prove a session's Bash runs the repo's tests and cannot read the run token. Needs verify-sfct-shared.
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
The `--real-claude` journey below is the exception: one real Claude Code session on the stand-in, which spends a person's own token.
Run it when a change could break a real session but not the fake, such as the session's permissions, the token staging or the `claude` version the runner pins.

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

### With a real Claude session

```bash
$S/run.sh dispatch script -- --real-claude                 # asks for your Claude token at a hidden prompt, then runs one real session
$S/launch.sh --dispatch --real-claude --web && $S/doctor.sh --web   # or start the run yourself on the Start page with your token,
$S/run.sh dispatch script -- --real-claude --run <run id>  #   then check it here before you approve its merge request
```

`--real-claude` builds the stand-in from the `dispatch-host-real` target of `python/Dockerfile`, which is the same host with the runner image's own `claude` in place of the fake, so both run the one version the runner pins.
Switching between the fake and the real `claude` recreates the host and the runner, because the new host has new host keys.
The token is read from the terminal with echo off, stored behind a secret handle as the Start page stores it, and is never in an argument, the output or the evidence.
With no terminal, as under an agent's shell, start the run on the Start page and pass `--run`.
The run uses Haiku 5.5 at low effort on the 200k preset and spends the token's own account, at most 200,000 tokens.
The default script journey and the browser driver need the fake `claude`, because their dummy token cannot authenticate a real one.
`run.sh dispatch` without `--real-claude` switches the stand-in back, and `verify.sh` without it refuses a stand-in with the real `claude`.

### A session's Bash, with no token

```bash
$S/run.sh dispatch script -- --bash-sandbox    # the runner image's claude, a scripted API on the stand-in, a dummy token
```

A writing session on the stand-in has Bash, and claude runs each command in its own bubblewrap sandbox so the command cannot read the run token.
`--bash-sandbox` proves both with no account: `scripted-api.py` plays the model on the stand-in, and `bash-sandbox.py` dispatches a job through the runner's own harness, with claude pointed at that API.
Run it after changing the session's Bash, its permissions, the stand-in's image or the `claude` version the runner pins.

## What it covers

`verify.sh`, on the copy with the host:

- the host's workspace is its own git copy of `workspace-template/`, with no sandbox yet, and the host's clone is at this checkout's HEAD
- a run started with a dummy token through the secret handle and the `haiku` alias: Preflight done, the fake claude's plan on the gate, the plan step naming the model id the session reported (`claude-haiku-5-5`), its turns and as many tool calls as its trace holds, then after approval the implement step done with the same model id, an `Edit` call in the trace, the merge request open from the agent's branch, and the edit on that branch in the bare repo
- the names a run's sessions have while they run, which the fake claude records: the worktree `~/.lab/worktrees/<run_id>/<step>-<n>-<attempt>`, the branch `run/<job_id>-<attempt>`, the `hc` session `sfct-<last 8 of the run id>-<step>-<n>-<attempt>`, and the session shell leading its own process group (the stand-in has no user service manager, so no scope is made there)
- `hc` on the runner is paired with the stand-in
- the first run's workspace is pinned at a build of the clone's HEAD, as its first job builds it
- the run's `run.json` names the layer and the commit of its workspace build, with the tool inventory, and gives its plan and implement steps the agent their pipeline names, and the implement step its `tool_use` map
- the clone then gets a new commit that adds a file the layer lays in, and a second run, started and held at its plan gate, builds the new HEAD: its pin is new and holds the file, and the first run's pin, build and files are unchanged
- after the runs: no sandbox directory, worktree, run branch or hc session on the host, no Claude Code state (`~/.claude`, `~/.claude.json`, `/tmp/claude-<uid>`) in the lab user's home or `/tmp`, the host's copy clean at the build of the clone's latest HEAD, the dummy token in no file of the host, and `workspace-template/` in this checkout unchanged
- `scripts/check-token-leak.sh` passes with the hc harness, and also searches the host's files

`verify.spec.ts`, in a real browser: the Start page takes a ticket, a budget, a model, an effort and a token in a password field. The run page lists Preflight and Plan, stops at the plan gate with the fake claude's plan and a Plan row naming `claude-haiku-5-5 (low)` and its tool call, and after Approve lists Implement with the same model id, and stops at the merge request gate. The API agrees at each step.

`real-claude.sh`, through `verify.sh --real-claude` on a stand-in with the real `claude`:

- the stand-in's `claude` is the runner's own version, and it holds no sandbox and no Claude Code state before the run
- a run on HOOK-102 with your token: Preflight done, a plan on the gate that is not the fake's, the plan step on the model the run asked for, then after approval the implement step done, an `Edit`, `Write` or `MultiEdit` call in its trace, the merge request open from the agent's branch, and files changed on that branch in the bare repo
- the implement session ran the repo's tests with pytest, and the last line that run printed
- `scripts/check-token-leak.sh --run <id> --finish` finds the token nowhere at the merge request gate, approves the merge request, finds the handle revoked once the run completes, and finds the token nowhere again
- afterwards no sandbox, worktree, run branch, staged token or prompt, or hc session on the host, and no Claude Code state in the lab user's home or `/tmp`
- the run view and the plan and implement traces go into `data/` only once the leak check passed

With `--run` it takes over a run you started on the Start page from wherever that run is, up to its merge request gate, approving its plan and its merge request as the journey does. It skips the model checks, because the run's model is yours to choose.
It does not judge the change against the ticket: a real session's diff differs each run.

`bash-sandbox.sh`, through `verify.sh --bash-sandbox` on a stand-in with the real `claude`:

- a job on the sandbox package, with one more test that looks for the job's dummy token in its own environment and in every process's under `/proc`: the session's one Bash call is the test command its prompt names, and every test passes
- the same session's next call writes a new file under `work/project`, and is approved: the test command's `cd work/project` does not move the folder the session's edit rule is read from
- the same job with `CLAUDE_CODE_SUBPROCESS_ENV_SCRUB` taken out of the session script: that test finds the token in the environment of `claude` and of the `timeout` around it, so the check can fail
- a job whose target lists a verify command (`cd python && uv run --frozen pytest ...`) on a copy of this repo's `python/`, `workspaces/agent-lab` and `.github`: the prompt names that command, the session runs it as one `cd work/project/python && ...` (Claude Code refuses two `cd`s in one command) and `uv` installs the locked packages and passes inside the command sandbox
- afterwards no sandbox, worktree, run branch, staged file or hc session on the host, and no Claude Code state in the lab user's home or `/tmp`

The map is in [features/README.md](features/README.md).

## Evidence

`$SFCT_VERIFY_EVIDENCE_DIR/dispatch/<run-id>/` as for every domain: `transcript.log`, `summary.json`, `screenshots/`, `data/`, the Playwright trace, and `logs/` on a failure.
On a failure read the `dispatch-host` and `agent-runner` logs first: the runner names the dispatch step that failed, and the host's sshd and `hc` errors are in its own log.

## When it fails

- `hc machine add failed` or `Permission denied (publickey)`: the key in the evidence directory and the one the host accepts differ. Run `cleanup.sh`, then `launch.sh --dispatch` again.
- `Host key verification failed` after the host container was removed: it has new host keys the runner does not trust. Run `cleanup.sh`, then `launch.sh --dispatch` again, which recreates the runner too.
- `template repo lock busy`: a run died holding the host's lock. Remove the host (`launch.sh` without `--dispatch`) and start again.
- `the lab user's home and /tmp hold no Claude Code state yet` fails: a run on this stand-in with an older `hc_dispatch.py` left it there. Run `cleanup.sh`, then `launch.sh --dispatch` again, with `--real-claude` for that journey.
- `the stand-in's clone is at this checkout's HEAD` fails: a commit landed after the host was launched, so its clone is older. Run `cleanup.sh`, then `launch.sh --dispatch` again.
- `the plan session failed: ... 401`: the stand-in runs the real `claude` and the token is not a valid Claude token, or has expired. Paste a fresh one.
- `the plan is the model's, not the fake claude's` fails: the host runs the fake. Run `launch.sh --dispatch --real-claude` and check that the doctor names the runner's `claude`.
- `no terminal to paste a token into`: the journey reads the token from the terminal, never from a pipe. Start the run on the Start page and pass `--run`.
- `is COMPLETED, not at its MR gate` or `has no use left to redeem` from the leak check: it reads the token through the run's handle, which the run revokes when it ends. Check a run with `--run` before you approve its merge request.
- `the package's tests and the token probe all pass` fails with `Sandbox dependencies not available` or `No permissions to create a new namespace`: claude's bubblewrap sandbox cannot start on the stand-in. The image needs `bubblewrap` and `socat`, and the container runs without Docker's default seccomp profile. Run `cleanup.sh` so the next launch rebuilds the host.
- `that write is approved, with the test command's cd behind it` fails with `Claude requested permissions to write to`: the session script no longer exports `CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1`, or the pinned `claude` stopped reading it, so a command's `cd` moves the folder the `./work/project` edit rule is read from.
- A step fails only here: the stand-in is the thing that differs from a lab host, so compare what `python/dispatch_host/` gives the session with what the workspace needs.
