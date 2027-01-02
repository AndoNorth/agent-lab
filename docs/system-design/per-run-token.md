---
status: implemented
date: 2026-11-23
updated: 2026-11-23
issues: [53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65]
scope: [secrets, runner, web, hc-dispatch]
---

# Per-run Claude token and the `hc` dispatch harness

## Problem

A ticket run needs to use the dispatching user's own Claude subscription token, entered in the UI.
The runner guard refused subscription tokens, Temporal history is durable and readable, and the agent step ran inside the shared `agent-runner` container instead of in a sandbox on the user's own machine.
Without this, a shared lab cannot attribute usage to the person who started a run, and cannot keep one member's token away from another.

## Goals

- The user pastes a token on the Start page and the run uses it for the plan and implement steps.
- The token never appears in Temporal history, n8n execution data after a call ends, logs, `docker inspect`, the run view, the trace, the runner volume or the merge request text.
- The agent step runs as a Claude Code session on the dispatching user's own herdr core, in a per-run worktree.
- `scripts/check-token-leak.sh` fails when the token appears in any of those places.

## Non-Goals

- Sharing a run with a second user (spike phase 5, see `rollout.md` in the lab docs).
- Moving the token route off n8n (issue 61).
- A service account for the code host or the tracker.
- Real usage accounting for per-user token runs (issue 65).

## Design

### Run chain

Web UI, then n8n webhooks (`api-secrets`, `api-runs-start`), then the wrapper, then the Temporal workflow `TicketToMrWorkflow`, then the `agent-runner` container, then `hc` over SSH to the user's core, then `claude -p` in a per-run worktree.
The runner, not the agent, commits the result, pushes the branch and opens the merge request.
n8n is the UI API layer and the tracker and code host adapter, and it does not hold run state.

### The token handle

- The wrapper keeps a `SecretStore` in memory (`python/ticket_agent/secrets.py`).
- `POST /secrets` stores the token and returns a handle.
- `POST /secrets/{handle}/redeem` returns the token and uses up one use.
- `GET /secrets/{handle}` reports whether the handle is still live, and never the value.
- A handle has `uses` from 1 to 20 and a `ttl_s` up to 3600 seconds.
- The Start page asks for 8 uses and 3600 seconds, because plan, implement, retries and feedback rounds each redeem it.
- The handle is not a secret.
  It is what travels in workflow inputs, so Temporal history never holds the token.
- The `api-secrets` n8n workflow has execution saving switched off.
  The token is in n8n's execution data only while the call is in flight.
- A wrapper restart drops every handle.
  A run restarted after that fails with "the run token handle was spent or expired", and the user starts a fresh run.

### Redeem and stage

`agent_runner/jobs.py` redeems the handle in the runner and gives the token to the harness as `AdapterInput.run_token` (`repr=False`).
`agent_runner/harness/hc_dispatch.py` then does the following:

1. Pair the `hc` machine once, with `hc machine add --via "ssh ..."` using the dedicated key.
2. Take a flock on the workspace, snapshot it into git and add a worktree at `~/.lab/worktrees/<run_id>/<step>-<n>-<attempt>`, on the branch `run/<job_id>-<attempt>`.
   With `SFCT_HC_WORKSPACE_SOURCE` set, a run's first job first builds the workspace inside the same flock and pins the commit it cut from, and the run's later jobs cut from that commit.
3. Tar the working files into the worktree, skipping symlinks.
4. Pipe the token over stdin into a 0600 file in `$XDG_RUNTIME_DIR`.
5. Start `claude -p` through `hc run --bg`, which reads the file into the child environment and deletes it first.
   `CLAUDE_CONFIG_DIR` and `CLAUDE_CODE_TMPDIR` point Claude Code's own state for the session (`.claude.json`, its backups, synced account settings, project memory and the session folders) at `.claude-session/` in the worktree, and its temp folder at `${TMPDIR:-/tmp}/<session name>`, a folder the session creates with a plain `mkdir` (it fails if the folder already exists, since other local users can write there) and that clean-up removes. The temp folder is not under the worktree because its bubblewrap bridge sockets need a short path: a unix socket path is cut at 107 bytes. None of it is left in the lab user's home or `/tmp` afterwards.
   With Bash on, `TMPDIR` points at that temp folder too, because the bubblewrap sandbox makes its sockets under it. That sandbox still leaves an empty file or folder in the lab user's home for each shell startup file and credential store it masks that was not there, such as `~/.bash_profile`, `~/.gitconfig`, `~/.npmrc` and `~/.config/gh`.
   An empty `~/.bash_profile` stops a login shell of the lab user from reading `~/.profile`. `hc` runs its commands from its own server, which no login shell starts.
6. Wait with a `timeout` wrapper and a `kill -0` liveness probe on a pid file.
7. Tar the result back, skipping symlinks, and remove the worktree, the session's temp folder and any staged file.

`claude` writes `--output-format stream-json --verbose` events to a file on the core.
The harness reads that file after the session and replays it into the run trace, so the run view shows each tool call and the tool count.
The trace is redacted and truncated by the runner, and no transcript stays on the core.

`claude` runs with `--tools` limited to the step's list, `--permission-mode dontAsk`, `--setting-sources project,local`, `--strict-mcp-config` and `--no-session-persistence`.
The user's own Claude settings are ignored.
`dontAsk` refuses every call that needs approval and is not in `--allowedTools`.
`acceptEdits` would also run `touch`, `mkdir`, `cp`, `mv` and `rm` with no entry for them.
`--allowedTools` approves Edit and Write only under `./work/project`, the folder copied back over the job workspace (`EDIT_RULE` in `hc_dispatch.py`).
A bare `Edit,Write` approval would let a session change any file the lab user can write, such as other runs' sandboxes, the template workspace the next run is cut from and the sandbox's own `AGENTS.md`.
Claude Code applies that rule to Write and to the output redirect of a listed command as well, and takes its `./` path from the session's folder, the sandbox root.
`--disallowedTools` refuses Read, Glob and Grep under `/proc`, where the session's own environment holds the token, in `$XDG_RUNTIME_DIR`, where every job's token and prompt wait until that job's session starts, and in the lab user's credential stores: `~/.ssh`, `~/.gnupg`, `~/.claude`, `~/.claude.json`, `~/.config`, `~/.local`, `~/.netrc`, `~/.git-credentials`, `~/.aws`, `~/.azure`, `~/.kube`, `~/.docker`, `~/.npmrc`, `~/.pypirc` and the shell histories (`DENIED_READS` in `hc_dispatch.py`).
The session's shell fills in `$XDG_RUNTIME_DIR`, because only the lab host knows where it is.
It also refuses every worktree's `.claude-session/`, its own included, which holds what `~/.claude` held before, and every session's temp folder under the lab user's temp folder (`sfct-*`).
The rest of the home folder stays readable, because the sandbox is under `~/.lab/worktrees` and a deny rule wins over every allow rule, so a rule for the whole home folder would refuse the session its own files.
The token is never in argv, logs, exceptions, results or Temporal history, and a per-job redactor scrubs the whole job result.

### Configuration

| Variable | Meaning | Default |
| -------- | ------- | ------- |
| `SFCT_HARNESS` | Harness factory, `agent_runner.harness.hc_dispatch:factory` for per-user token runs | the model gateway harness |
| `SFCT_HC_MACHINE` | Name of the paired `hc` machine, required | none |
| `SFCT_HC_SSH_TARGET` | `user@host` the runner uses to reach the core | none |
| `SFCT_HC_SSH_KEY` | Path of the runner's private key inside the container | none |
| `SFCT_HC_WORKSPACE` | Template workspace the worktree is cut from | none |
| `SFCT_HC_WORKSPACE_SOURCE` | Checkout of this repo on the core. When set, each run's first job builds `SFCT_HC_WORKSPACE` from it with its `scripts/build-workspace.sh` | none, no build |
| `SFCT_HC_WORKSPACE_LAYER` | The layer under `workspaces/` that build lays over the template | `agent-lab` |
| `SFCT_HC_BASH` | `1` turns Bash on for writing sessions, and tells the session to run the repo's tests with `python -m pytest -q` in `./work/project`, which the pytest rules of the runner image's agent approve. The harness also passes the `permissions.allow` entries of the workspace's `.claude/settings.json` as `--allowedTools`, because Claude Code ignores that list in a sandbox nobody has trusted. A listed command runs and any other is refused, except the commands Claude Code counts as read-only, such as `ls`, `cat` and `grep`, which run inside the sandbox only. An entry that is not a permission rule, or an Edit or Write entry, which would approve edits outside `./work/project`, fails the step. Each command runs in Claude Code's own bubblewrap sandbox (`CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1`), in a PID namespace of its own with no credentials in its environment, so it cannot read the token from the environment of `claude` under `/proc`. The core then needs `bwrap`, `socat` and unprivileged user namespaces: without `bwrap` the session does not start, and without `socat` or user namespaces every command fails. Claude Code also replaces `dontAsk` with its default permission mode, which in a `-p` session refuses the same calls. The session also sets `CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1`, so the shell goes back to the sandbox root after each command: Claude Code reads the `./work/project` of the Edit rule from the shell's current folder, and refuses every later edit once a command such as the test command's `cd work/project` has moved it. The stand-in dispatch host has all three and turns Bash on | off |
| `SFCT_HC_NIX` | `1` runs `claude` inside the workspace flake's dev shell (profile `worker`, or `observer` for a read-only step) when the workspace has a `flake.nix`. A core without nix then fails the step with exit 96. Otherwise the host's tools are used | off |

`factory()` raises `HarnessUnavailable` naming `SFCT_HC_MACHINE` or `SFCT_HC_WORKSPACE` when either is empty.
The guard still refuses an ambient OAuth token, and allows only one redeemed from a handle for that run.

### Start page flow

`web/src/features/start/StartPage.tsx` posts the token through `web/src/lib/api.ts` to `api-secrets`, gets the handle, then starts the run with the handle, a budget and the model.
The field is a password input and is cleared after the post.

### Leak check

`scripts/check-token-leak.sh` starts one mock profile run with a fake token, lets it reach the merge request gate, then searches for the token and its base64 forms in these places:

- Temporal history of the run
- n8n executions
- logs and `docker inspect` of every stack container
- the wrapper run view and trace
- the runner job state and traces
- the files of the stand-in dispatch host, when the stack has one (`launch.sh --dispatch`)
- the merge request body on the mock code host
- the ticket's comments on the mock tracker

Exit 0 means absent everywhere, exit 1 names each place with a count, and exit 2 is a setup error or an unchecked place.
`scripts/test-check-token-leak.sh` proves it can fail.
It runs on the mock profile, with the fake harness or, through `verify-sfct-dispatch`, with `hc_dispatch` against the stand-in host.

A fake token cannot authenticate a real Claude session, so a real token is checked on a run that already has one.
`check-token-leak.sh --run <id>` takes a run at its merge request gate, reads its handle from the run's Temporal history, redeems one use into a file only its own user can read, and searches the same places for that token.
It removes the file at once and never prints the token.
`--finish` then approves the merge request, waits for the run to complete, checks that the handle no longer answers, and searches every place again.
The handle is revoked when the run ends, so a completed run cannot be checked.
`verify-sfct-dispatch --real-claude` runs this on a real session against the stand-in host.

## Validation

- Unit tests for the secret store (use counts, ttl, ranges), the `hc_dispatch` harness with an injected `HcRunner`, and the redactor.
- A workflow test for `api-secrets` that checks execution saving is off.
- The leak check on an isolated mock copy (`SFCT_STACK_SUFFIX=-leak`), run in both directions.
- The leak check's `--run` mode on a real session through `verify-sfct-dispatch --real-claude`.
- A Bash command of a session cannot read the token, on the stand-in host with no token, through `verify-sfct-dispatch --bash-sandbox`.
- A live smoke test: `E2E / Manual QA` below.

## Open Questions

- Do Anthropic's terms allow a subscription token to drive an automated runner on a shared server?
  This needs a decision before the lab is opened to others.

## Out of Scope

- Handle revoke at run end and refusal of handle and harness mismatches at start (issue 62).
- A redeem only runner key (issue 63).
- `hc` hardening: pairing that survives container re-creates, exit 124 mapping, `XDG_RUNTIME_DIR` in the `hc` environment (issue 64).
- Usage, cache tokens, turn limits and the shared inference limit (issue 65).

## Rulings

| Ruling | Cost if wrong |
| ------ | ------------- |
| A handle is reusable up to 20 times within one hour | The token sits in wrapper memory for up to an hour and any holder of the integration key can redeem it |
| The token passes through n8n in transit with execution saving off | A crash during the call can leave it in n8n's database |
| The runner process holds the integration key and the harness does not | A compromised runner reaches the wrapper and gateway admin routes |
| Handles are not revoked at run end | A longer exposure window |
| The sandbox is a working directory with a tool list, not a jail | A prompt injected ticket can act as the user within the allowed tools |

## E2E / Manual QA

Observed on 2026-11-23, through the UI with Ando's own token and the haiku model, against the `ASCII-1` ticket in the file tracker and the GitLab sandbox project.

| Step | Result |
| ---- | ------ |
| Plan session | 25 s, 1,836 tokens, confidence shown as 90 percent |
| Plan approval | Waited 187.6 s for a human |
| Implement session | 27.1 s, 2,175 tokens, 6 turns, added `scripts/tree.sh` |
| Merge request | `!9` on the sandbox project, one file, prints a 3 row and a 5 row tree |
| Leftovers on the core | No worktree, staged file or session transcript |
| Leak check | Exit 0 clean, exit 1 with an injected log line |

Bugs found by the live run and fixed: the runner could not resolve the lab host (`extra_hosts` in `compose.yaml`), and `hc machine ls` prints JSON, which the harness read as words.

## References

- `python/ticket_agent/secrets.py`, `python/ticket_agent/api.py`, `python/ticket_agent/workflows.py`
- `python/agent_runner/jobs.py`, `python/agent_runner/harness/hc_dispatch.py`
- `workflows/api-secrets.json`, `web/src/features/start/StartPage.tsx`, `web/src/lib/api.ts`
- `scripts/check-token-leak.sh`, `scripts/test-check-token-leak.sh`
- Operator docs of the first lab (its operator repo): `docs/factory-spike.md`, `rollout.md`, `runbook.md`
