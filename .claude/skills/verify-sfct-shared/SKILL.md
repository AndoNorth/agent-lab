---
name: verify-sfct-shared
description: Shared harness for the verify-sfct-* skills - starts this checkout's isolated mock stack on spare ports without touching any stack it did not start, runs a read-only doctor, runs a domain verifier (ports, workflow, web, guardrails, sandbox), keeps and redacts the evidence, and cleans up. Use it to prove a change to the factory works before opening a PR, when a verify-sfct-<domain> skill points here, or to start, check or stop the verification environment. It verifies no feature itself.
---

# verify-sfct-shared

The common machinery behind every `verify-sfct-<domain>` skill.
A domain skill owns what to prove and how to drive it.
This skill owns how to start the stack, check it is worth driving, keep the proof and tear down.
Read it cold: nothing here assumes you have seen the repository.

Every path below is relative to the repo root.
Set `S=.claude/skills/verify-sfct-shared/scripts` to keep the commands short.

## Which domain proves my change

| You changed | Run | Takes |
| --- | --- | --- |
| a tracker or code host operation, a backend under `workflows/backends/`, the port contract | `$S/run.sh ports` | seconds |
| the run workflow, the Temporal activities, the wrapper, an `api-*` or `int-llm-plan` workflow, the local backends | `$S/run.sh workflow` | about 3 minutes |
| anything under `web/` | `$S/run.sh web both` | about 3 minutes |
| `python/agent_runner/harness/hc_dispatch.py`, `python/dispatch_host/`, the `dispatch` profile, the run token path | `$S/run.sh dispatch` | about 3 minutes cold, 1 minute warm |
| the budget, the retries, the inference gateway, the run-start cap, the runner's environment, any env name | `$S/run.sh guardrails` | about 5 minutes |
| the live profile, the sandbox scripts, the GitHub backend against a real repo | `$S/run.sh sandbox` (not on a machine without a GPU, see the sandbox skill) | several minutes per ticket |

`.gitattributes` holds the path tags this table summarises: `git check-attr verify -- <path>` names the domains a file owes, and `scripts/verify-owed.sh` lists what the whole branch owes and whether a passing run still covers it.

`$S/list-domains.sh` lists the domains that exist right now and the drivers each ships.
A change that crosses domains runs each of them.

## Prerequisites

- Docker, `jq`, `curl`, `openssl`, `git`, `uv` (the guardrails domain, and `mcp.sh`, which the doctor runs), and `npx` for the n8n-community check, which needs network on its first run.
- Nothing from the owner's checkout: the mock stack runs on env files this skill makes with fresh random keys, and holds no real token.
- Web domain only, once: `cd web && npm ci`, then `$S/setup.sh` (the pinned Playwright into `.claude/skills/node_modules`).
  The browser is the Chromium Playwright already keeps under `~/.cache/ms-playwright`.

## Run

```bash
$S/run.sh <domain> [script|playwright|axi|both] [-- <arguments for the domain>]
```

`run.sh` starts what the domain needs (`prepare.sh` of the domain, which calls `launch.sh` and the doctor), runs the drivers, writes the evidence and exits 1 on any failure.
A domain's `prepare.sh`, `verify.sh` or `drive.sh` that is not executable stops it before anything runs, naming the file, with exit 2.
`script` wraps the repository's own check scripts, `playwright` runs `verify.spec.ts`, `axi` runs `drive.sh` through chrome-devtools-axi, and `both` is the last two.
With no driver every driver the domain ships runs.
The result is one line, `run: <domain> PASS|FAIL - evidence in <dir>`.

To start the stack by hand, and to look at it:

```bash
$S/launch.sh [--backends local] [--tracker <backend> --codehost <backend>] [--web] [--dispatch [--real-claude]]
$S/doctor.sh [--no-stack] [--web] [--browser]
$S/cleanup.sh [--keep-stack] [--volumes]
```

## The isolated copy

One checkout gets one isolated copy of the stacks, named from the checkout's path: a compose suffix such as `-v79e0a5`, a block of ten ports from `SFCT_VERIFY_PORT_BASE` (default derived from the path, between 20000 and 31990), and a state directory in the evidence directory.
It is the `SFCT_STACK_SUFFIX` mechanism of `scripts/stack.sh`, so Traefik is left out and n8n answers on `SFCT_N8N_HOST_PORT`.
The ports of the block are, in order: n8n, Temporal, Temporal UI, wrapper, mock service, local-backend, gateway, web app, jira-tracker.

Rules that hold for every script here:

- It never stops, resets or removes a stack it did not start.
  `launch.sh` records the stack it started in `$SFCT_VERIFY_EVIDENCE_DIR/stack/owned.env`, and refuses when a compose project of the copy or a port of the block exists without that record.
  `launch.sh` first runs `prune-stale.sh`, which removes the containers, networks, labelled volumes and built images (`ticket-agent-<suffix>-wrapper` and the rest) of any `-v<6 hex>` stack whose checkout no longer exists (a deleted worktree), and never a stack whose checkout is still on disk. It reads the checkout from the compose working directory of the stack's containers and from the `agent-lab-checkout<suffix>` volume on which `stack.sh up` records it, so the volumes and images a `cleanup.sh` leaves go too once the checkout is deleted. A stack with no containers from before that record existed, or from before `cleanup.sh --volumes` kept it, is kept, because its volumes and images record no directory. `prune-stale.sh --dry-run` lists them.
  `cleanup.sh` stops only a recorded stack, through `scripts/stack.sh`, and never by process name or by port alone.
- It never prints a secret value.
  Output goes through `scripts/secrets.sh`, which replaces every secret value with `<redacted:NAME>`, and a run fails when a value is found anywhere in its evidence.
  The doctor prints whether a variable is set, not what it holds.
- The default ports (80, 5678, 7233, 8100, 8000, 8400) are a developer's own stack and are never used.

To drive a script of the repository by hand against the copy, `source $S/env.sh` first: it exports the suffix, the ports, `SFCT_N8N_URL`, `SFCT_MOCK_ADMIN_DIRECT_URL`, `SFCT_GATEWAY_DIRECT_URL` and the env file paths the scripts read.

## The stand-in dispatch host

`launch.sh --dispatch` adds a container, `dispatch-host`, to the copy and runs the agent through `SFCT_HARNESS=agent_runner.harness.hc_dispatch:factory` against it, the way a lab platform does.
It needs no account, no Claude token, no administrator step and no file outside the repo and the evidence directory.

- The container runs sshd, git, `hc` and a fake `claude` (`python/dispatch_host/`).
  The fake prints a stream-json result, reads `README.md` and answers with a plan in the plan step, and edits that file in an implement step.
  Its init event names the model id the real binary resolves an alias to (`haiku` is `claude-haiku-5-5`), which is what the step rows record.
  It also writes Claude Code's own state (`.claude.json`, `.claude/`, `claude-<uid>`) where the real binary does, so a check of the host after a run sees what a real session leaves.
- `launch.sh` makes an ed25519 key in `$SFCT_VERIFY_EVIDENCE_DIR/stack/dispatch/`. The runner mounts the private half, and the host accepts the public half. `hc` pairs on the first run.
- At start the host copies `workspace-template/` (mounted read-only) into its own filesystem and commits it there.
  `hc_dispatch` commits a snapshot into the folder it points at, so `SFCT_HC_WORKSPACE` is that copy, never the repo.
- `stack.sh` also writes a git bundle of this checkout's HEAD beside the key, and the host clones it to `/home/lab/agent-lab`.
  It sets `SFCT_HC_WORKSPACE_SOURCE` to that clone, so each run's first job builds the workspace from it at its HEAD.
  The clone is as of launch: a commit made after `launch.sh` needs `cleanup.sh` and a new launch before a run sees it.
- The layer's preflight checks uv, node, vp and the docker CLI, so the host image has those at pinned versions too.
  The docker CLI has no daemon behind it on the host, so the mock stack checks cannot run there.
- The container has no volume: removing it removes the copies.
- A launch without `--dispatch` removes the host and runs the fake harness again.
  The other domains need that, because their journeys read canned patches.
- The run token is a dummy value that goes through the Start page's secret handle path like a real one, unless the host runs the real `claude` (below).
- The settings it makes (`SFCT_MOCK_DISPATCH_KEY` and `SFCT_DISPATCH_CLAUDE` for `stack.sh`, then the `SFCT_HC_*` names) are in [docs/guides/platform-provisioning.md](../../../docs/guides/platform-provisioning.md#trying-the-dispatch-path-with-no-lab-host).

`launch.sh --dispatch --real-claude` builds the host with the runner image's own `claude` in place of the fake, so a run on it is a real Claude Code session that needs a person's own token.
A switch between the two recreates the host and the runner, and `verify-sfct-dispatch` says how to run a real session, or a session's Bash with no token.

`doctor.sh` names the stand-in's state when the copy has one: container health, which `claude` it runs, the commit its workspace copy started at, the sandboxes and snapshot commits it holds, the harness the product runs, and whether `hc` on the runner is paired.
It is not a proof that a real lab host works: the fake `claude` has no model, and even the real one runs with no lab users, nix or firewall.

## A session with a person

`launch.sh` exits and leaves the web server (its own `setsid` process group) and the containers running.
A browser that starts a page's server when the page stops answering, and stops it when the page goes idle, cannot stop what `launch.sh` left.
`session.sh` is the same start as a foreground command that a launcher can stop:

```bash
$S/session.sh [--dispatch [--real-claude]] [--backends local] [--seed] [--down]
```

- It runs `launch.sh --web` with the flags it was given, and reuses a copy this skill already started.
- `--seed` runs `scripts/seed-runs.sh` once the copy answers, so the run list and the metrics have data.
  It adds twelve runs, so it needs room for twelve run starts under the copy's cap of 50 an hour, and it cancels open runs and resets the mock tracker.
  `--seed` and `--down` are for a session started by hand: a saved start command runs again after every idle stop, so leave them off it.
- It prints `session: web <url>` once the page answers, then waits.
- On TERM, INT or HUP it stops the web server through the pidfile `cleanup.sh` uses (never by name or port) and exits 0.
  The containers stay, so the next start takes seconds and keeps the runs. With `--down` it also runs `cleanup.sh --volumes`, which removes the containers, volumes and the copy's n8n key, and the runs with them.
- If the web server or a container that ran at the start stops, it exits 1 and names it, after the same cleanup.
  Without `--down`, a launcher that restarts its command then brings the page back: the containers are reused and the web server starts again. With `--down` the failure stop removes the copy, so the restart starts again from nothing.
- It writes nothing outside the repository and the evidence directory, and prints no secret.

Use it as the start command of any browser a person watches, for example a page opened with a saved start command:

```bash
$PWD/.claude/skills/verify-sfct-shared/scripts/session.sh
```

From nothing with the images cached the Start page answers in about 30 s. The copy uses about 740 MiB in containers and about 500 MiB for the web dev server, and the dev server reloads edits under `web/`.
Whoever starts a session with no launcher to stop it ends it with TERM to the process group, and with `--down` when nothing should stay.

## Doctor

Read-only.
It answers "is this copy worth driving?": the tools exist, the env names are set (names only), the stack was started by this skill, every port of the block is published by a container of that stack, the product answers with the mock profile and the backends the record names, n8n has its workflows deployed and active, and with `--web` the web app runs from this checkout and its `/webhook` proxy reaches this copy's n8n.
The last line is the verdict: `doctor: worth driving`, or `doctor: NOT worth driving, fix the FAIL lines first`, and each `FAIL` line says what to fix.
Run it first, and again whenever a result looks strange.

## MCP servers of the copy

An agent session that does not load the repository's `.mcp.json` can use `scripts/mcp.sh` to reach the copy's two n8n MCP servers from a shell:

```bash
$S/mcp.sh instance list                                  # n8n's built-in server: 3 tools
$S/mcp.sh instance call search_workflows '{}'            # the copy's deployed workflows
$S/mcp.sh community list                                 # n8n-mcp through npx: the n8n_* tools
$S/mcp.sh community call n8n_list_workflows '{"limit":3}'
```

The owner's setup is automatic: `scripts/bootstrap-n8n-owner.sh` turns on instance-level MCP while it holds the owner's session and saves the token to `stacks/.n8n-mcp-token<suffix>` (mode 600) beside the API key.
`mcp.sh` reads both files and never prints them.
The copy deploys its workflows with `availableInMCP`, so `search_workflows` finds them; `execute_workflow` runs them with their real (mock) effects.
`community` runs `npx -y n8n-mcp` with `WEBHOOK_SECURITY_MODE=moderate`, without which it refuses localhost, and needs network for the first fetch.
The doctor reports the tool count of each server; a failure of n8n-community is an info line there, because it needs npx and network that the mock stack otherwise does not.

## Evidence

Every run writes to `$SFCT_VERIFY_EVIDENCE_DIR/<domain>/<run-id>/`, default `.verify-evidence/` at the repo root, which is gitignored.

| Path | What it holds |
| --- | --- |
| `transcript.log` | everything the run printed, redacted: the prepare step, then the driver output, then the verdict |
| `summary.json` | domain, verdict, commit, branch, profile, backends, start and end, and the result of each driver |
| `stack.txt` | the containers of the copy and their status when the run ended |
| `logs/` | on a failure, the last 80 lines of every container of the copy, redacted |
| `screenshots/NN-<name>.png`, `data/*.json` | Playwright: numbered in capture order, and the API views read back after each action |
| `playwright-output/<test>/trace.zip` | the Playwright trace (`node_modules/.bin/playwright show-trace <zip>`) |
| `axi/transcript.log`, `axi/screenshots/`, `axi/data/` | the chrome-devtools-axi driver's equivalents |
| `<domain>/latest` | symlink to the newest run |

`cleanup.sh` never touches the evidence, so it survives the stack.

Proof standards, which every domain verifier follows:

- Exercise the real path: the web app's own buttons, the product's own webhooks.
- A click is not proof: read the resulting page text, and read the same fact back from the API.
- Report an unreachable path with the command tried and the precondition that was missing.
  Never report a skipped path as verified through another one.
- Fail loud: the message names what was expected and what was observed.

Evidence on this machine is not evidence for a reviewer.
To put a run in a PR, follow [reporting-evidence.md](reporting-evidence.md).

## Which browser

Playwright always launches its own Chromium, the newest one under `~/.cache/ms-playwright`.
chrome-devtools-axi has two modes, chosen by one variable:

| Mode | When | How |
| --- | --- | --- |
| Launch (default) | Anyone, nothing to set up | `env.sh` starts a private session with that Chromium and `--no-sandbox`, because the default bridge does not start under WSL |
| Attach | You want a real browser, or the UI is only reachable from another browser | `export SFCT_VERIFY_CDP_URL=http://<host>:<port>` of a browser started with remote debugging on |

In attach mode `env.sh` sets `CHROME_DEVTOOLS_AXI_BROWSER_URL` and drops the launch settings, and `doctor.sh` checks that the endpoint answers the DevTools protocol.
Any Chromium browser started with `--remote-debugging-port` works.
If you use the `browser-cdp` helper, `eval "$(browser-cdp ensure)"` starts one and prints the endpoint for `SFCT_VERIFY_CDP_URL`.
Launch mode clears any inherited `CHROME_DEVTOOLS_AXI_BROWSER_URL`, so a verifier never drives your own browser unless you set `SFCT_VERIFY_CDP_URL`.

`SFCT_VERIFY_WEB_URL` is also overridable, so the axi driver can drive a UI that this skill did not start.
The `lab` domain does that for a running lab.
When you run `chrome-devtools-axi` by hand, `source $S/env.sh` first.
`innerText` is upper-cased by the app's CSS in many places, so a driver matches on `textContent`.

## Features

The harness's own map is [features/README.md](features/README.md): launch, doctor, evidence, cleanup.
Each domain skill has its own map for what it proves.

## Helpers

| File | Use |
| --- | --- |
| `scripts/launch.sh`, `doctor.sh`, `run.sh`, `cleanup.sh`, `session.sh`, `list-domains.sh`, `setup.sh` | the commands above |
| `scripts/secrets.sh` | the redacting filter and `--scan <dir>`, which fails when a secret value is in a file |
| `scripts/publish-evidence.sh` | publish chosen screenshots and small logs to the `verify-evidence` branch and print commit-pinned links for a PR, see [reporting-evidence.md](reporting-evidence.md) |
| `scripts/check-mr-body.sh` | lint a PR body draft: local paths, branch-pinned links, secrets, oversize bodies |
| `scripts/env.sh`, `axi-lib.sh` | sourced by the scripts: the isolated copy's names and ports, and the `axi_*` helpers of `drive.sh` files |
| `lib/evidence.ts`, `lib/product.ts` | Playwright: `evidenceFor(testInfo)` with `step`, `check`, `shot`, `json`; and the product's API read as a second view |
| `playwright.config.ts` | one project per sibling `verify-sfct-<domain>/verify.spec.ts` |

See [README.md](README.md) for the layout and how to add a domain.
