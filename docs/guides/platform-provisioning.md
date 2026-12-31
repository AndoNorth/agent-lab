# Provisioning a platform

A platform is one deployment of the factory: a host that runs the stack, a workspace that agents are dispatched into, and the repos they work on.
This page says which repo owns which part, and which settings tie them together.
`docs/guides/dev-env-setup.md` covers a developer machine, and `docs/guides/adding-a-provider.md` covers adding a tracker, code host, harness or model.

## Three repos, three jobs

| Repo | Holds | Generic or specific |
| ---- | ----- | ------------------- |
| The factory (this repo) | The wrapper, the Temporal workflow, the agent runner, the n8n workflows, the web app and `workspace-template/` | Generic. It names no host, account or product. |
| The AI workspace | What a dispatched session starts in: `AGENTS.md`, agents, pipelines, `domains.yaml`, `locks.yaml`, skills, repo cards, permissions | Specific to the platform, started from `workspace-template/` |
| The operator repo | Runbooks, the inventory of hosts, ports and accounts, and the scripts that stage, start and check the stack | Specific to the platform |

The workspace is deployed to the dispatch host.
The operator repo stays with the people who run the platform, and it is what sets the settings below.

## The workspace

Start a workspace by copying `workspace-template/`, then fill in `repos/` and the permissions in `.claude/settings.json`.
Keep `.claude/preflight.sh` as the template has it, and put what your platform needs in `.claude/platform-preflight.sh`.
The template preflight runs that file after the generic checks, so a template update replaces the generic part cleanly.
`workspace-template/README.md` has the full contract and lists every file.

What the factory reads from a workspace:

| File or directory | Read by | Without it |
| ----------------- | ------- | ---------- |
| `pipelines/` | The wrapper, to list pipelines and to run a ticket on one | Every ticket runs the built-in flow |
| `domains.yaml` and `locks.yaml` | The worker, to check a spec at its gate. The workspace extends them, never the engine. An unregistered domain only warns the reviewer (a registered one improves naming and overlap tracking); an unknown lock blocks approval | Any domain and lock is accepted |
| `.claude/agents/`, `.claude/skills/`, `AGENTS.md` | The dispatched session | The session has no roster or instructions |
| `.claude/preflight.sh` | The Preflight step, in the session's own environment | The run has no preflight |

## The settings that wire a platform

Set these where the stack is started, which is the operator repo's launch script, or the env files `scripts/stack.sh` reads.
Secrets (`SFCT_INTEGRATION_KEY`, `SFCT_REDEEM_KEY`, `SFCT_GIT_TOKEN`) belong in the gitignored env files and are never written down here.

### Where the factory finds the workspace

| Setting | Meaning | Default |
| ------- | ------- | ------- |
| `SFCT_WORKSPACE_DIR` | Host path of the workspace, mounted read-only at `/workspace` in the worker and at `/workspace/pipelines` in the wrapper | `workspace-template/` in this repo |
| `SFCT_PIPELINES_DIR` | Where the wrapper reads pipelines inside its container. Use `/workspace/pipelines` | Empty, the built-in flow |
| `SFCT_REGISTRY_DIR` | Where the worker reads `domains.yaml` and `locks.yaml` inside its container. Use `/workspace` | Empty, any domain and lock is accepted |
| `SFCT_TARGETS_FILE` | The registry of repos a run may target, as the container sees it | Empty, the registry shipped in the image (the sandbox only) |
| `SFCT_TARGETS_HOST_FILE` | The host path of the deployment's own registry, mounted at `/config/targets.yaml`; `stack.sh` also builds the code host allow list from it | Empty, `python/targets.yaml` |

`SFCT_WORKSPACE_DIR` moves the pipelines and the registries together.
The mock profile sets the other two in `stacks/ticket-agent/mock.env`, so a platform copies those two lines.

### How an agent is dispatched

Dispatch uses `SFCT_HARNESS=agent_runner.harness.hc_dispatch:factory`.
The runner then reaches the dispatch host over ssh, with `hc`, and starts `claude -p` in a per-run worktree cut from the workspace.

| Setting | Meaning | Default |
| ------- | ------- | ------- |
| `SFCT_HARNESS` | The harness. `fake` has no model and canned patches | `fake` |
| `SFCT_HC_SSH_TARGET` | `user@host` of the dispatch host. With no pairing and no target the harness fails with `SFCT_HC_SSH_TARGET is not set` | None |
| `SFCT_HC_SSH_KEY` | Host path of the dedicated key `hc` uses, mounted into the runner | None |
| `SFCT_HC_MACHINE` | The name the machine has in `hc` | None, required |
| `SFCT_HC_WORKSPACE` | Path of the workspace on the dispatch host, the template of each worktree | None, required |
| `SFCT_HC_WORKSPACE_SOURCE` | Path of a checkout of this repo on the dispatch host. When set, each run's first job builds the workspace from it, see below | None, the workspace is deployed by hand |
| `SFCT_HC_WORKSPACE_LAYER` | The layer under `workspaces/` the build lays over the template | `agent-lab` |
| `SFCT_HC_NIX` | Run the session in the workspace's nix shell | `0` |
| `SFCT_HC_BASH` | Give a writing session Bash, to run the repo's tests and the commands the workspace's allow list names. Each command runs in Claude Code's bubblewrap sandbox, so the dispatch host needs `bwrap`, `socat` and unprivileged user namespaces ([per-run-token.md](../system-design/per-run-token.md#configuration)) | `0` |

`SFCT_HC_MACHINE` and `SFCT_HC_WORKSPACE` have no default.
The harness fails naming whichever one is unset.
Before turning `SFCT_HC_BASH` on, give the lab user a `~/.bash_profile` that reads `~/.profile`, if it has none: the first session with Bash otherwise leaves an empty one, which a login shell of that user reads instead.

### Building the workspace at run start

With `SFCT_HC_WORKSPACE_SOURCE` set, the first job of each run runs `scripts/build-workspace.sh` from that checkout, at its `HEAD`, into `SFCT_HC_WORKSPACE`.
The build runs inside the dispatch lock with the snapshot and the worktree add, so no other job sees a half-built copy.
The harness pins the commit the run's first sandbox was cut from in a file in the workspace's `.git/sfct-runs/`, and the run's later jobs cut from it, so a build at another run's start never changes a run between its steps.
A run's pin is deleted 30 days after its first job, and a run still waiting at a gate after that gets a fresh build at its next job.
A failed build fails the job with the build's message, and no session starts.
The dispatch host needs `git`, `flock` and `jq` for the build, and the checkout's `HEAD` is what gets built, so keep it on `main` or the commit you want.
`SFCT_WORKSPACE_DIR` reads the same copy when the stack and the dispatch host are one machine.

### What a run reads and keeps

| Setting | Meaning | Default |
| ------- | ------- | ------- |
| `SFCT_MIRROR_DIR` | Host directory of bare mirrors, mounted read-only at `/mirrors` in the runner | `./data/mirrors` |
| `SFCT_MIRROR_MAX_AGE_H` | How old a mirror may be before a run is refused | `24` |
| `SFCT_ARTIFACTS_VOLUME` | Where run artifacts and `run.json` are kept, mounted at `/artifacts` | A Docker volume, which `compose down -v` deletes |
| `SFCT_DRAWIO_EXPORT` | How the engine exports a spec's figures: `docker`, a program run as `<program> <source> <image> <flags>`, or `fake` (a plain stand-in for a stack with no Docker). The runner image has no Docker. | Empty: no figures are exported, and the shaper is not asked for any |
| `SFCT_TRACKER_BACKEND`, `SFCT_CODEHOST_BACKEND` | Which tracker and code host the stack uses | `github` |

Point `SFCT_ARTIFACTS_VOLUME` at a host directory on any platform that wants its run records to outlive the containers.
Create it before the stack starts, and keep it outside the workspace, because a workspace deploy deletes files that are not in its source.

## Trying the dispatch path with no lab host

The mock stack can stand in for the dispatch host, so the whole `hc_dispatch` path runs with no account, no Claude token and no administrator step.
`SFCT_MOCK_DISPATCH_KEY=<private key file> ./scripts/stack.sh mock up` adds the `dispatch` profile, and the verify skills do it for you with `launch.sh --dispatch` (see `verify-sfct-shared`).

| What | How the stand-in does it |
| ---- | ------------------------ |
| The host | A `dispatch-host` container on the runner's network: sshd, git, `hc`, the runner image's pytest, bubblewrap and socat, and a fake `claude` that prints a stream-json result, edits `README.md` and writes Claude Code's own state where the real binary does. Its source is `python/dispatch_host/` and the `dispatch-host` target of `python/Dockerfile`. It runs without Docker's default seccomp profile, which refuses the namespaces bubblewrap creates |
| The workspace | Built at start from a clone of this repo's HEAD, which `stack.sh` bundles and the host clones, when `SFCT_HC_WORKSPACE_SOURCE` names it, laid over the template copy the container makes at start. `hc_dispatch` commits a snapshot into the folder `SFCT_HC_WORKSPACE` names, so that folder is a copy and never the repo. The container has no volume, so removing it removes the copies |
| The key | You give the private key file. The runner mounts it at `/run/hc/id` and the host accepts the `.pub` beside it. `launch.sh` makes one in the evidence directory |
| The settings | `stack.sh` exports `SFCT_HARNESS=agent_runner.harness.hc_dispatch:factory`, `SFCT_HC_MACHINE=dispatch-stand-in`, `SFCT_HC_SSH_TARGET=lab@dispatch-host`, `SFCT_HC_WORKSPACE=/home/lab/workspace` and, unless the shell sets it, `SFCT_HC_BASH=1`. They are shell variables, so they outrank `mock.env` |
| The token | Any value. A run that has one passes Preflight first, then plan and implement each redeem the handle and stage it on the host. The fake `claude` only checks that one is set |
| A real session | `SFCT_DISPATCH_CLAUDE=real` builds the host from the `dispatch-host-real` target instead, with the runner image's own `claude` in place of the fake. A run on it is a real Claude Code session, which needs a person's own token and reaches Anthropic over the container's network. Switching recreates the host, whose new host keys the runner then rejects until it is recreated too, which `launch.sh` does |

What it proves: pairing over ssh, Preflight on a real checkout of the template, the copy in and back, the cleanup of the sandbox and session, and that the token is nowhere afterwards.
With the real `claude`, it also proves a real session plans, edits and runs the repo's tests through the dispatch path, and that a real token is nowhere afterwards.
What it does not: a real lab host's users, nix or a firewall, and with the fake `claude` a real model or a real Bash command.
Run `verify-sfct-dispatch` to check it, and `verify-sfct-shared`'s doctor to see its state.

## Bringing up a new platform

1. Copy `workspace-template/` into a new workspace repo, fill in `repos/`, set the permissions, and add `.claude/platform-preflight.sh` for the platform's own checks.
2. Create the operator repo, with an inventory of the hosts, ports and accounts and a launch script that sets the settings above.
3. Deploy the workspace to the dispatch host, at the path `SFCT_HC_WORKSPACE` names, or put a checkout of this repo there and set `SFCT_HC_WORKSPACE_SOURCE` so each run builds it.
4. Start the stack with `SFCT_WORKSPACE_DIR`, `SFCT_PIPELINES_DIR`, `SFCT_REGISTRY_DIR` and the dispatch settings set.
5. Start a run on a small ticket, check that Preflight passes and that the run reaches its first gate.
