# Ticket-to-MR software factory - agent context

## Purpose
This repository is a workspace for AI automation: no-code and low-code workflows (n8n),
agent servers, MCP servers, and RAG. Temporal with the Python SDK (`python/`) drives n8n
for durable agent automation (the ticket-to-MR agent).
Workflows are shared as PoCs with clients and colleagues. They are version-controlled
as JSON files in the `workflows/` directory.

---

## Architecture

```
http://localhost          ← Traefik (port 80) → n8n UI and webhooks
http://localhost:8081     ← Traefik dashboard (inspect routing)
http://localhost:5678     ← n8n direct access (fallback)
localhost:7233            ← Temporal gRPC (stacks/temporal, independent of n8n)
http://localhost:8233     ← Temporal UI
http://localhost:8100     ← ticket-agent wrapper API (stacks/ticket-agent)
http://localhost:8400     ← inference gateway: every model call, token ledger, limits (stacks/ticket-agent)
```

Every published port is bound to 127.0.0.1 only.

| Component   | Image           | Purpose                              |
|-------------|-----------------|--------------------------------------|
| n8n         | n8nio/n8n       | Workflow engine, UI, webhook server  |
| PostgreSQL  | postgres:16     | Persistent workflow + credential DB  |
| Traefik     | traefik:v3.6    | Reverse proxy, routes port 80 → n8n  |
| Temporal    | temporalio/temporal | Dev server (SQLite), durable workflows |

Config lives in `stacks/n8n/`, `stacks/temporal/` and `stacks/ticket-agent/`. Credentials and secrets are in `stacks/n8n/.env`
(gitignored — never commit this file).

Adding a tracker, code host, harness or model: [docs/guides/adding-a-provider.md](docs/guides/adding-a-provider.md).
Bringing up a new platform (workspace, operator repo and the settings that wire them): [docs/guides/platform-provisioning.md](docs/guides/platform-provisioning.md).

Setup: [docs/guides/repo-setup.md](docs/guides/repo-setup.md) (one-time repo setup, skills) then
[docs/guides/dev-env-setup.md](docs/guides/dev-env-setup.md) (stacks up, MCP connected, gotchas).

---

## Git and PRs

Branch, worktree and commit conventions: `.claude/rules/git-conventions.md`.
PR title and body format: `.claude/skills/pr-format/SKILL.md` (use it before any `gh pr create`).

Open issues carry one `theme:` label.
`theme: security` is tokens, credentials and least privilege.
`theme: usage-cost` is the Claude cost ledger and limits.
`theme: ui` is the Start page and run page.
`theme: factory` is the pipeline, roster, workspace and validation steps.

---

## Repo map

- `python/`: the wrapper, Temporal workflow and activities (`ticket_agent`), the agent runner, the trackers (`jira_tracker`, `local_backend`), the inference gateway and the mock APIs.
- `web/`: the React web app.
- `workflows/`: n8n workflows, with the per-backend ones under `workflows/backends/`.
- `stacks/` and `scripts/`: the stack definitions and the tooling that runs them (`scripts/stack.sh`).
- `workspace-template/`: the AI workspace the factory dispatches agents into (agents, pipelines, preflight), copied and filled in per environment.
- `seeds/`: data the mock and local stacks start from.
- `evals/harness-bench/`: a benchmark that is meant to be rerun against other harnesses and models.
- `docs/`: `design/` for current specs, `superpowers/` for the original PoC spec and plans, `archive/` for material kept for reference only.

## Building the factory

The factory has two parts that deploy together to one machine and stay separate in the repo.
The engine is `python/` (wrapper, Temporal workflow, agent runner, gateway), `web/` and `workflows/`.
It owns the step types, schemas, gates, the run record and the UI.
The AI workspace is `workspace-template/`, copied and filled in per environment.
It owns the prompts, agent definitions, skills, pipelines and the command guard in `.claude/hooks/`.

- Keep `workspace-template/` generic: no hosts, accounts or lab paths. `scripts/check-workspace-template.sh` fails on them.
  An environment's own rules go in its copy, for example `.claude/hooks/local-patterns.txt`.
- The template's `.claude/CLAUDE.md` is a symlink to `AGENTS.md`, because Claude Code loads `CLAUDE.md` and the check enforces the link.
- A new run step is a registry entry in `python/pipelines.py` plus an activity, and a new workflow behaviour is behind `workflow.patched` so runs in flight replay.
- Specs live in `docs/system-design/` and are updated in place, one per problem: `per-run-token.md`, `targets.md`, `shared-domain-locks.md`, `evidence-scoring.md`, `ui-theme.md`, `ui-user-story.md`.
  Read the one for the area you touch before changing it, and the epic #68 for how the pieces fit.
- Nothing here may depend on a contributor's personal skills, plugins or notes: every prompt, skill, agent and schema a run uses is a file in this repo or the workspace.

---

## Testing a change

Prove a change works with the `verify-sfct-*` skills before opening a PR.
Start with `.claude/skills/verify-sfct-shared/SKILL.md`: it starts an isolated copy of the mock stack on spare ports
(never touching a stack it did not start), runs a domain verifier, and keeps redacted evidence.
`.claude/skills/verify-sfct-shared/scripts/list-domains.sh` lists the domains:

| Domain | Proves |
|--------|--------|
| `verify-sfct-ports` | tracker and code host operations against the port contract |
| `verify-sfct-workflow` | the ticket-to-MR run end to end, on the mock and the local backends |
| `verify-sfct-web` | the web app in a real browser, with Playwright and chrome-devtools-axi |
| `verify-sfct-guardrails` | env names, credentials, budget, retries, limits, worker offline |
| `verify-sfct-sandbox` | the live profile against the GitHub sandbox repo (owner's machine only) |
| `verify-sfct-workspace` | the AI workspace template in `workspace-template/`, with no stack |
| `verify-sfct-lab` | a running lab UI in a real browser, read-only (needs `SFCT_VERIFY_WEB_URL`) |

Run one with `.claude/skills/verify-sfct-shared/scripts/run.sh <domain>`.
The UI drivers launch a private Chromium by default.
Set `SFCT_VERIFY_CDP_URL` to drive a real browser that is already running with remote debugging on, see "Which browser" in the shared skill.

---

## Claude + n8n Integration

### n8n MCP Servers
Two servers are configured in `.mcp.json`, with secrets read from the gitignored
`.claude/settings.local.json` `env` block. Setup steps live in
[docs/guides/dev-env-setup.md - MCP Setup](docs/guides/dev-env-setup.md#mcp-setup).

- `n8n-mcp` (primary): n8n's built-in instance MCP server at `http://localhost/mcp-server/http`.
  Build workflows from SDK code (`create_workflow_from_code`, `update_workflow`), then
  `validate_workflow`, `test_workflow`, `publish_workflow`. Also `search_nodes`,
  `search_workflow_executions`, first-class Agents (`create_agent`, `call_agent`), data tables.
  Call `get_workflow_sdk_reference` before building.
- `n8n-community`: `czlonkowski/n8n-mcp` via `npx`. Tools are `n8n_*` (`n8n_create_workflow`,
  `n8n_update_partial_workflow`, `n8n_autofix_workflow`) plus `search_nodes`, `get_node`,
  `search_templates`, `validate_node`. The skills in `.claude/skills/` are written against these names.

Prefer `n8n-mcp` for building and running workflows here. Use `n8n-community` for node
documentation, templates, and autofix. If a skill names a tool that does not exist on
`n8n-mcp`, look for the `n8n-community` equivalent.
Both need the n8n stack running. Always validate a workflow before publishing it.

### n8n Skills
Skills from czlonkowski/n8n-skills live in `.claude/skills/` and auto-activate when you work
on n8n workflows (expression syntax, node configuration, workflow patterns, validation,
Code node JS/Python, agents, error handling, subworkflows, and more).
They are not tracked in git: `skills-lock.json` is the manifest.

Restore after a fresh checkout (see [docs/guides/repo-setup.md](docs/guides/repo-setup.md#skills)):
```
./scripts/install-skills.sh
```

Add or update a skill, then commit `skills-lock.json`:
```
npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y
```

---

## Primary Use Case: ticket → agent → merge request

The ticket-to-MR agent (`python/ticket_agent`, `web/`) follows this pattern:

```
[Web app: pick a ticket and a budget]
  → tracker: fetch the issue (GitHub by default, a local file tracker with no account)
  → plan: a model call, then a human approval gate
  → implement: Claude Code in the agent runner, on a local model, pushes a branch
  → code host: open a pull request (GitHub by default, a local bare repo with no account), then a human review gate
  → tracker: set the status and comment on the ticket with the PR link
```

Temporal runs the workflow, and n8n holds one `int-*` workflow per tracker or code host operation.
The code host is GitHub or GitLab (`SFCT_CODEHOST_BACKEND`), and a mixed run (GitHub tracker, GitLab code host) works on the mock profile.
The JIRA tracker (#14) is read-only through `acli`.

---

## Workflow Development Workflow

1. **Design** — describe the workflow to Claude; use `search_nodes` and
   `get_workflow_best_practices` to find appropriate nodes and patterns
2. **Build** — use `create_workflow_from_code` to push the workflow to n8n
3. **Validate** — always run `validate_workflow` before activating
4. **Test** — trigger manually from the n8n UI, check executions with `search_workflow_executions`
5. **Export** — run `./scripts/export-workflows.sh` to save JSON to `workflows/` (not for the ticket-agent
   workflows: copy the change into `workflows/*.json` by hand and deploy with `./scripts/deploy-workflows.sh`)
6. **Commit** — `git add workflows/ && git commit -m "feat: <workflow name>"`

---

## Useful Commands

```bash
# Start the stack
docker compose -f stacks/n8n/compose.yaml up -d

# Stop the stack
docker compose -f stacks/n8n/compose.yaml down

# Temporal dev server (gRPC :7233, UI :8233)
docker compose -f stacks/temporal/compose.yaml up -d

# All three stacks in one profile (live: GitHub sandbox + Ollama, mock: no network), with workflows deployed
./scripts/stack.sh mock up
./scripts/stack.sh live up

# Quick local gate: format check, lint, types and unit tests for python/ and web/ (no stack needed)
./scripts/check.sh

# Optional nix dev shell (direnv allow): pins the toolchain and runs the format and lint checks as git hooks,
# and ./scripts/check.sh as the pre-push hook (about 85 s). Bypass with --no-verify (docs/guides/dev-env-setup.md)

# Check a tracker and code host against the port contract, and the ticket-agent system end to end (mock)
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1
./scripts/check-ticket-agent.sh

# Guardrails (budget, rate limits, retries, pause, offline worker) end to end, about 4.5 minutes, not in CI:
# run it before pushing a change to the workflow, gateway, budget or retry code (stack up with SFCT_RATE_CAP_PER_HOUR=50)
./scripts/check-guardrails.sh

# No-account demo: file tracker + local code host (see docs/guides/dev-env-setup.md#local-backends-no-account)
SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh mock up
./scripts/check-local-backends.sh

# View logs
docker compose -f stacks/n8n/compose.yaml logs -f n8n

# Export all workflows to workflows/
./scripts/export-workflows.sh

# Import workflows from workflows/ into n8n
./scripts/import-workflows.sh

# Generate a secure encryption key
openssl rand -hex 32
```

---

## Safety Rules

- Never edit workflows that are actively being used in production directly via API.
  Always deactivate first, edit, validate, then reactivate.
- The `N8N_ENCRYPTION_KEY` in `.env` must never change once credentials are stored —
  it will make all saved credentials unreadable.
- Credentials (JIRA tokens, GitLab PATs, API keys) are stored encrypted in PostgreSQL
  and never appear in exported workflow JSON files.
