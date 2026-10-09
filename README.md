# AI Automation Workspace

A local workspace for AI automation: no-code and low-code workflows (n8n),
agent servers, MCP servers, and RAG, with Temporal and the Python SDK planned for
durable agent orchestration.
Workflows are version-controlled as JSON files so they can be shared with clients and colleagues.

---

## What's included

| Component         | Purpose                                                       | Ref |
|-------------------|---------------------------------------------------------------|-----|
| **n8n**           | Workflow automation engine + UI                               | [docs/n8n](docs/n8n/README.md) |
| **PostgreSQL 16** | Persistent storage for workflows, credentials, and executions | [stacks/n8n](stacks/n8n/compose.yaml) |
| **Traefik**       | Reverse proxy - serves n8n at `http://localhost` (port 80)    | [Traefik](docs/n8n/README.md#traefik-explained) |
| **Temporal**      | Dev server for durable workflows, UI at `http://localhost:8233` | [stacks/temporal](stacks/temporal/compose.yaml) |
| **n8n MCP**       | Built-in and community MCP servers giving Claude access to n8n | [MCP Setup](docs/dev-env-setup.md#mcp-setup) |
| **n8n-skills**    | Claude Code skills for n8n expression syntax, node config, etc | [Skills](docs/repo-setup.md#skills) |

---

## Getting started

1. [docs/repo-setup.md](docs/repo-setup.md) - one-time: prerequisites, stack config, skills
2. [docs/dev-env-setup.md](docs/dev-env-setup.md) - bring up the n8n and Temporal stacks, connect MCP, gotchas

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
│   ├── repo-setup.md        # One-time: prerequisites, stack config, skills
│   ├── dev-env-setup.md     # Stacks up, MCP connected, gotchas
│   ├── n8n/                 # Traefik, export/import, building workflows, credentials
│   └── agent-servers/
│       └── openhands/       # Setup guides for the OpenHands agent server and Canvas
├── .mcp.json                # MCP servers (n8n-mcp, n8n-community); secrets come from env vars
├── skills-lock.json         # Skill manifest, restored by scripts/install-skills.sh
├── AGENTS.md                # Agent instructions (CLAUDE.md is a symlink, see below)
└── .claude/
    ├── CLAUDE.md            # Symlink to ../AGENTS.md
    ├── settings.json        # Pre-approves the MCP servers
    ├── rules/               # Git conventions
    ├── settings.local.json  # Your secrets in an env block (gitignored)
    └── skills/              # pr-format (tracked) + installed n8n skills (gitignored, restored from skills-lock.json)
```
