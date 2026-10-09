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

## Getting started

See [docs/dev-environment-setup.md](docs/dev-environment-setup.md): prerequisites, bringing up the n8n and Temporal stacks, restoring skills, MCP setup, and gotchas.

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
│   ├── dev-environment-setup.md  # Bring-up, MCP setup, gotchas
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

With the MCP servers connected (see [MCP setup](docs/dev-environment-setup.md#mcp-setup)) and n8n-skills installed, Claude can:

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
