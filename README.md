# AI Automation Workspace

A local workspace for AI automation: no-code and low-code workflows (n8n),
agent servers, MCP servers, and RAG, with Temporal and the Python SDK planned for
durable agent orchestration.
Workflows are version-controlled as JSON files so they can be shared with clients and colleagues.

---

## What's included

| Component         | Purpose                                                       |
|-------------------|---------------------------------------------------------------|
| **n8n**           | Workflow automation engine + UI                               |
| **PostgreSQL 16** | Persistent storage for workflows, credentials, and executions |
| **Traefik**       | Reverse proxy — serves n8n at `http://localhost` (port 80)   |
| **Temporal**      | Dev server (`stacks/temporal/`) for durable workflows, UI at `http://localhost:8233` |
| **n8n MCP**       | Built-in and community MCP servers giving Claude access to n8n |
| **n8n-skills**    | Claude Code skills for n8n expression syntax, node config, etc|

---

## Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (includes Docker Compose v2)
- [uv](https://docs.astral.sh/uv/) — for the Python workspace in `python/`
- [Node.js 18+](https://nodejs.org/) — for `npx` (skills restore and the community MCP server)
- [Claude Code](https://claude.ai/code) — for AI-assisted workflow development

---

## Quick Start

### 1. Copy and configure the environment file

```bash
cp stacks/n8n/.env.example stacks/n8n/.env
```

Edit `stacks/n8n/.env`:
- Set `GENERIC_TIMEZONE` to your timezone (e.g. `Europe/London`)
- Set `N8N_ENCRYPTION_KEY` to a random secret: `openssl rand -hex 32`
- Leave everything else as-is for now; you'll add the API key in step 4

### 2. Start the stack

```bash
docker compose -f stacks/n8n/compose.yaml up -d
```

All three services start: PostgreSQL, Traefik, and n8n.
n8n waits for PostgreSQL to be healthy before starting.

### 3. Open n8n and complete setup

Open **http://localhost** and follow the setup wizard to create your account.

> **Direct access fallback:** n8n is also available at `http://localhost:5678`
> if Traefik is stopped or you need to bypass the proxy.

### 4. Set up the MCP servers

Follow [MCP Setup](#mcp-setup) below, then restart Claude Code.

### 5. Install n8n-skills

```bash
./scripts/install-skills.sh
```

This restores the skills pinned in `skills-lock.json` (from
[czlonkowski/n8n-skills](https://github.com/czlonkowski/n8n-skills)) into `.claude/skills/`.
They give Claude deep knowledge of n8n expression syntax, node configuration,
workflow patterns, and validation.
The installed skills are not tracked in git.
To add or update one, run `npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y`
and commit the updated `skills-lock.json`.

---

## MCP Setup

Two MCP servers are configured side by side in `.mcp.json`.
Use `n8n-mcp` day to day; add `n8n-community` for node docs, templates and deeper validation.

| Server          | What it is                                             | Auth                       |
|-----------------|--------------------------------------------------------|----------------------------|
| `n8n-mcp`       | n8n's built-in instance MCP server (primary)           | MCP access token           |
| `n8n-community` | [czlonkowski/n8n-mcp](https://github.com/czlonkowski/n8n-mcp), run with `npx` | n8n REST API key           |

The n8n skills in `.claude/skills/` target the `n8n-community` tool names (`n8n_*`).

### 1. Config files

- `.mcp.json` (committed) defines both servers and reads secrets from environment variables.
  It contains no secrets.
- `.claude/settings.json` (committed) pre-approves both servers.
- `.claude/settings.local.json` (gitignored) holds your secrets in an `env` block.
  Claude Code applies it at startup, so `.mcp.json` picks the values up.

Create `.claude/settings.local.json` with the two variables you will fill in below:

```json
{
  "env": {
    "N8N_MCP_TOKEN": "<built-in MCP access token>",
    "N8N_API_KEY": "<n8n REST API key>"
  }
}
```

### 2. Built-in server: `n8n-mcp`

1. In n8n, go to **Settings → Instance-level MCP** and enable MCP access
2. Copy the access token into `N8N_MCP_TOKEN` (the token only, without a `Bearer ` prefix)

The server is served at `http://localhost/mcp-server/http` through Traefik, so the stack must be running.
Tools include `search_workflows`, `create_workflow_from_code`, `validate_workflow`, `test_workflow`, `publish_workflow` and `create_agent`.

### 3. Community server: `n8n-community`

1. In n8n, go to **Settings → n8n API** and create an API key
2. Put it in `N8N_API_KEY`

It talks to n8n directly at `http://localhost:5678/api/v1` and needs Node.js 18+ for `npx`.
`N8N_API_KEY` is optional: without it the server still serves node documentation and validation, but the `n8n_*` management tools fail.
Tools include `search_nodes`, `get_node`, `validate_workflow`, `search_templates`, `n8n_create_workflow` and `n8n_update_partial_workflow`.

### 4. Restart and verify

Restart Claude Code. The servers are pre-approved by the committed `.claude/settings.json`; if prompted, approve both.
Run `claude mcp list` - `n8n-mcp` and `n8n-community` should both show `Connected`.

---

## Folder Structure

```
.
├── stacks/
│   ├── n8n/
│   │   ├── compose.yaml     # Docker Compose - n8n, PostgreSQL, Traefik
│   │   ├── .env             # Your local secrets (gitignored)
│   │   ├── .env.example     # Template - copy to .env
│   │   └── init-data.sh     # Creates the n8n PostgreSQL user on first run
│   └── temporal/
│       └── compose.yaml     # Temporal dev server (gRPC :7233, UI :8233)
├── python/                  # uv-managed Python workspace (Temporal SDK, n8n client)
├── workflows/               # Exported n8n workflow JSON - commit these
├── scripts/                 # export/import workflows, restore skills
├── docs/
│   └── agent-servers/
│       └── openhands/       # Setup guides for the OpenHands agent server and Canvas
├── .mcp.json                # MCP servers (n8n-mcp, n8n-community); secrets come from env vars
├── skills-lock.json         # Skill manifest, restored by scripts/install-skills.sh
├── AGENTS.md                # Agent instructions (CLAUDE.md is a symlink, see below)
└── .claude/
    ├── CLAUDE.md            # Symlink to ../AGENTS.md
    ├── settings.json        # Pre-approves the MCP servers
    ├── settings.local.json  # Your secrets in an env block (gitignored)
    └── skills/              # Installed n8n skills (gitignored, restored from skills-lock.json)
```

---

## Traefik Explained

Traefik is a reverse proxy that sits in front of n8n. In this setup it does one thing:
route HTTP requests on port 80 to n8n's internal port 5678.

```
You → http://localhost:80 → Traefik → n8n:5678
```

**Why use it instead of exposing n8n directly?**
- Cleaner URLs (no port number)
- Adds a standard HTTP layer that's easy to extend (rate limiting, auth middleware, etc.)
- Drop-in upgrade path to HTTPS — just uncomment the production block

**Traefik dashboard:** Open **http://localhost:8080** to see all registered routes and
service health. Useful for debugging if n8n isn't loading.

### Upgrading to HTTPS (production)

When you're ready to expose n8n on a real domain with SSL:

1. Point your domain (e.g. `n8n.yourdomain.com`) at this machine
2. Open ports 80 and 443 in your firewall
3. In `stacks/n8n/.env`, set:
   ```
   DOMAIN_NAME=yourdomain.com
   SUBDOMAIN=n8n
   SSL_EMAIL=you@yourdomain.com
   ```
4. In `stacks/n8n/compose.yaml`, follow the `PRODUCTION ONLY` comments:
   - Uncomment the `websecure` entrypoint and `certificatesresolvers` lines in the Traefik command
   - Uncomment port `443:443`
   - In the n8n labels, replace the local HTTP labels with the HTTPS ones
   - Update `N8N_HOST`, `N8N_PROTOCOL`, and `WEBHOOK_URL` env vars

---

## Workflow Export / Import

Workflows live in the PostgreSQL database at runtime. Export them to `workflows/` as
JSON files so they can be committed to git.

```bash
# Export all workflows → workflows/
./scripts/export-workflows.sh

# Import workflows from workflows/ → n8n
./scripts/import-workflows.sh
```

Each workflow becomes a separate `.json` file named after the workflow ID. These files
are human-readable and diff-friendly — you can review changes with `git diff`.

> **Note:** Credentials are stored encrypted in the database and are **not** included
> in exported workflow JSON. When importing on a fresh instance, you'll need to
> re-enter credentials in n8n's credential manager.

---

## Using Claude to Build Workflows

With the MCP servers connected (see [MCP Setup](#mcp-setup)) and n8n-skills installed, Claude can:

- Search for nodes by capability and validate configs (`search_nodes`, `validate_node_config`)
- Build workflows from SDK code (`create_workflow_from_code`, `update_workflow`) on `n8n-mcp`
- Validate, test, and publish them (`validate_workflow`, `test_workflow`, `publish_workflow`)
- Check execution history (`search_workflow_executions`, `get_workflow_execution`)
- Build first-class n8n Agents (`create_agent`, `call_agent`)
- Find templates and node docs, and partially update workflows, on `n8n-community`

**Workflow development loop:**
1. Describe the workflow to Claude
2. Claude searches for relevant nodes and templates
3. Claude builds and pushes the workflow via the n8n MCP server
4. Validate and test in the n8n UI
5. Export with `./scripts/export-workflows.sh` and commit

---

## JIRA / GitLab Credentials

Store credentials in n8n's built-in credential manager (**Credentials** in the left sidebar),
not in environment variables or workflow nodes.

| Service  | Credential type         | What you need                              |
|----------|-------------------------|--------------------------------------------|
| JIRA     | HTTP Header Auth        | `Authorization: Basic base64(email:token)` |
| GitLab   | HTTP Header Auth        | `PRIVATE-TOKEN: <your-pat>`                |
| Slack    | OAuth2 or Webhook URL   | Incoming webhook URL                       |

JIRA API tokens: https://id.atlassian.com/manage-profile/security/api-tokens
GitLab PATs: Profile → Access Tokens → create with `api` scope

---

## Common Commands

```bash
# Start
docker compose -f stacks/n8n/compose.yaml up -d

# Stop
docker compose -f stacks/n8n/compose.yaml down

# Restart n8n only
docker compose -f stacks/n8n/compose.yaml restart n8n

# Follow n8n logs
docker compose -f stacks/n8n/compose.yaml logs -f n8n

# Export workflows to git
./scripts/export-workflows.sh

# Import workflows from git
./scripts/import-workflows.sh
```

### Temporal

```bash
# Start the dev server (gRPC on localhost:7233, UI on http://localhost:8233)
docker compose -f stacks/temporal/compose.yaml up -d

# Stop (data persists in the temporal_data volume)
docker compose -f stacks/temporal/compose.yaml down

# Stop and wipe all Temporal data
docker compose -f stacks/temporal/compose.yaml down -v
```

The Temporal stack is independent of n8n: start either, both, or neither.
It runs `temporal server start-dev` with an embedded SQLite database, for local development only.
Workers and clients connect to `localhost:7233` in the `default` namespace.
