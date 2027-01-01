# Developing the factory

How to work on this repo day to day.
Do the one-time setup in [repo-setup.md](repo-setup.md) first, then bring the stacks up with [dev-env-setup.md](dev-env-setup.md).
What runs is described in [stacks/README.md](../../stacks/README.md), and the scripts are catalogued in [scripts/README.md](../../scripts/README.md).

## How the repo is built

The factory has two parts that deploy together to one machine and stay separate in the repo.
The engine is `python/` (wrapper, Temporal workflow, agent runner, gateway), `web/` and `workflows/`.
It owns the step types, schemas, gates, the run record and the UI.
The AI workspace is `workspace-template/`, copied and filled in per environment.
It owns the prompts, agent definitions, skills, pipelines and the command guard in `.claude/hooks/`.

- `workspaces/agent-lab/` is this repo's own layer on the template, with its repo card, domains, run target, guard patterns and preflight.
  `scripts/build-workspace.sh DEST [COMMIT]` makes a deployed copy from the template plus the layer at a commit, in its own git folder, and leaves the copy's run state alone.
  The `hc` harness runs that build at each run start when `SFCT_HC_WORKSPACE_SOURCE` names a checkout on the dispatch host ([platform-provisioning.md](platform-provisioning.md#building-the-workspace-at-run-start)).
  Build instead of linking the folder, because the harness commits snapshots into the folder it points at.
  Improve a generic rule in the template and a rule that names this repo in the layer; see [the layer's README](../../workspaces/agent-lab/README.md).
- Keep `workspace-template/` generic: no hosts, accounts or lab paths. `scripts/check-workspace-template.sh` fails on them.
  An environment's own rules go in its copy, for example `.claude/hooks/local-patterns.txt`.
- The template's `.claude/CLAUDE.md` is a symlink to `AGENTS.md`, because Claude Code loads `CLAUDE.md` and the check enforces the link.
- A new run step is a registry entry in `python/pipelines.py` plus an activity, and a new workflow behaviour is behind `workflow.patched` so runs in flight replay.
- Specs live in [docs/system-design/](../system-design/) and are updated in place, one per problem.
  Read the one for the area you touch before changing it, and the epic #68 for how the pieces fit.
  The phases a run moves through are in [docs/system-design/sdlc/](../system-design/sdlc/README.md).
- Nothing here may depend on a contributor's personal skills, plugins or notes: every prompt, skill, agent and schema a run uses is a file in this repo or the workspace.

## The default flow

The default pipeline takes a ticket to a merge request (`python/ticket_agent`, `web/`), and it follows this pattern:

```
[Web app: pick a ticket and a budget]
  -> tracker: fetch the issue (GitHub by default, a local file tracker with no account)
  -> plan: a model call, then a human approval gate
  -> implement: Claude Code in the agent runner, on a local model, pushes a branch
  -> code host: open a pull request (GitHub by default, a local bare repo with no account), then a human review gate
  -> tracker: set the status and comment on the ticket with the PR link
```

Temporal runs the workflow, and n8n holds one `int-*` workflow per tracker or code host operation.
The code host is GitHub or GitLab (`SFCT_CODEHOST_BACKEND`), and a mixed run (GitHub tracker, GitLab code host) works on the mock profile.
The JIRA tracker (#14) is read-only through `acli`.

## Developing n8n workflows

1. **Design**: describe the workflow to Claude. Use `search_nodes` on `n8n-community` to find appropriate nodes and patterns.
2. **Build**: use `n8n_create_workflow` on `n8n-community` (or the REST API) to push the workflow to n8n; `n8n-mcp` cannot create workflows.
3. **Validate**: always run `n8n_validate_workflow` before activating.
4. **Test**: trigger manually from the n8n UI, and check executions with `n8n_executions`.
5. **Export**: run `./scripts/export-workflows.sh` to save JSON to `workflows/`.
   This is not for the ticket-agent workflows: copy the change into `workflows/*.json` by hand and deploy with `./scripts/deploy-workflows.sh`.
6. **Commit**: `git add workflows/ && git commit -m "feat: <workflow name>"`.

The MCP servers and the n8n skills that support this are described in [AGENTS.md](../../AGENTS.md#claude--n8n-integration).

## Daily commands

```bash
# All three stacks in one profile (live: GitHub sandbox + Ollama, mock: no network), with workflows deployed
./scripts/stack.sh mock up
./scripts/stack.sh live up

# Quick local gate: format check, lint, types and unit tests for python/ and web/ (no stack needed)
./scripts/check.sh

# Optional nix dev shell (direnv allow): pins the toolchain and runs the format and lint checks as git hooks,
# and ./scripts/check.sh as the pre-push hook (about 85 s). Bypass with --no-verify (see dev-env-setup.md)

# Check a tracker and code host against the port contract, and the ticket-agent system end to end (mock)
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1
./scripts/check-ticket-agent.sh

# Guardrails (budget, rate limits, retries, pause, offline worker) end to end, about 4.5 minutes, not in CI:
# run it before pushing a change to the workflow, gateway, budget or retry code (stack up with SFCT_RATE_CAP_PER_HOUR=50)
./scripts/check-guardrails.sh

# Fill the run list and the metrics with twelve finished runs on the mock stack (stack up with SFCT_RATE_CAP_PER_HOUR=50)
./scripts/seed-runs.sh

# Use the factory in a browser a person watches: the isolated mock copy with the web app, in the foreground.
# It prints the web URL, stops the web server it started when told to stop (TERM, INT or HUP), and exits non-zero naming
# the web server or container that stopped. Run it as the start command of the browser page, so a page that went idle
# comes back by itself (about 30 s from nothing, seconds when the containers are still up).
# It takes the flags of launch.sh (--dispatch [--real-claude], --backends local). --seed (fill the run list, and reset
# the mock tracker) and --down (remove the copy and its runs on stop) are for a session started by hand, never for the
# saved start command. See the verify-sfct-shared skill, "A session with a person".
.claude/skills/verify-sfct-shared/scripts/session.sh

# Refill the wrapper's metrics database from every run.json the runner holds (it does this itself when the file is new)
docker exec ticket-agent-wrapper-1 python -m ticket_agent.metrics rebuild

# Report the lab host's CPU and memory to the wrapper every 15 seconds (run on the host, not in a container)
SFCT_WRAPPER_URL=http://localhost:8100 SFCT_INTEGRATION_KEY=... python -m ticket_agent.sampler

# No-account demo: file tracker + local code host (see python/local_backend/README.md)
SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh mock up
./scripts/check-local-backends.sh

# One stack on its own, and its logs
docker compose -f stacks/n8n/compose.yaml up -d
docker compose -f stacks/n8n/compose.yaml down
docker compose -f stacks/temporal/compose.yaml up -d
docker compose -f stacks/n8n/compose.yaml logs -f n8n

# Export all workflows to workflows/, or import them into n8n
./scripts/export-workflows.sh
./scripts/import-workflows.sh

# Generate a secure encryption key
openssl rand -hex 32
```
