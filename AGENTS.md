# AI Automation Workspace - Claude Context

## Purpose
This repository is a workspace for AI automation: no-code and low-code workflows (n8n),
agent servers, MCP servers, and RAG. Temporal with the Python SDK (`python/`) is planned
to drive n8n for durable agent automation.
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

Adding a tracker, code host, harness or model: [docs/agents/adding-a-provider.md](docs/agents/adding-a-provider.md).

Setup: [docs/repo-setup.md](docs/repo-setup.md) (one-time repo setup, skills) then
[docs/dev-env-setup.md](docs/dev-env-setup.md) (stacks up, MCP connected, gotchas).

---

## Git and PRs

Branch, worktree and commit conventions: `.claude/rules/git-conventions.md`.
PR title and body format: `.claude/skills/pr-format/SKILL.md` (use it before any `gh pr create`).

---

## Claude + n8n Integration

### n8n MCP Servers
Two servers are configured in `.mcp.json`, with secrets read from the gitignored
`.claude/settings.local.json` `env` block. Setup steps live in
[docs/dev-env-setup.md - MCP Setup](docs/dev-env-setup.md#mcp-setup).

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

Restore after a fresh checkout (see [docs/repo-setup.md](docs/repo-setup.md#skills)):
```
./scripts/install-skills.sh
```

Add or update a skill, then commit `skills-lock.json`:
```
npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y
```

---

## Primary Use Case: JIRA → Code Agent → GitLab → JIRA

The first workflows in this repo follow this pattern:

```
[Webhook / Schedule]
  → JIRA: fetch issue / requirements
  → opencode agent: generate implementation plan + execute it
  → GitLab: create merge request with the changes
  → JIRA: comment on ticket with MR link + summary
```

### Relevant n8n nodes

| Step             | Node type                     | Notes                                      |
|------------------|-------------------------------|--------------------------------------------|
| JIRA fetch       | HTTP Request (JIRA REST API)  | GET /rest/api/3/issue/{issueKey}           |
| JIRA comment     | HTTP Request                  | POST /rest/api/3/issue/{issueKey}/comment  |
| opencode agent   | HTTP Request or Execute Cmd   | Depends on how opencode is exposed         |
| GitLab MR        | HTTP Request (GitLab API)     | POST /projects/{id}/merge_requests         |
| Error handling   | Error Trigger node            | Catch failures, notify via JIRA/Slack      |

JIRA credentials: create a "Header Auth" credential with
`Authorization: Basic base64(email:api_token)` or use the native Jira node.

GitLab credentials: Personal Access Token with `api` scope, stored as HTTP Header Auth.

### opencode agent integration
If opencode exposes an HTTP endpoint, use the HTTP Request node with:
- Method: POST
- Body: `{ "prompt": "{{ $json.description }}", "context": "..." }`
- Response: poll or stream depending on the API

If opencode runs as a CLI tool on the host, use the Execute Command node
(requires n8n to have access to the host shell — only available in self-hosted mode).

---

## Workflow Development Workflow

1. **Design** — describe the workflow to Claude; use `search_nodes` and
   `get_workflow_best_practices` to find appropriate nodes and patterns
2. **Build** — use `create_workflow_from_code` to push the workflow to n8n
3. **Validate** — always run `validate_workflow` before activating
4. **Test** — trigger manually from the n8n UI, check executions with `search_workflow_executions`
5. **Export** — run `./scripts/export-workflows.sh` to save JSON to `workflows/`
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
# and ./scripts/check.sh as the pre-push hook (about 85 s). Bypass with --no-verify (docs/dev-env-setup.md)

# Check a tracker and code host against the port contract, and the ticket-agent system end to end (mock)
./scripts/check-ports.sh http://localhost/webhook/int http://localhost/webhook/int --ticket 1
./scripts/check-ticket-agent.sh

# Guardrails (budget, rate limits, retries, pause, offline worker) end to end, about 4.5 minutes, not in CI:
# run it before pushing a change to the workflow, gateway, budget or retry code (stack up with RATE_CAP_PER_HOUR=50)
./scripts/check-guardrails.sh

# No-account demo: file tracker + local code host (see docs/dev-env-setup.md#local-backends-no-account)
TRACKER_BACKEND=file CODEHOST_BACKEND=local ./scripts/stack.sh mock up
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
