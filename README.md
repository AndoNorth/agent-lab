# AI Automation Workspace

A local workspace for AI automation: no-code and low-code workflows (n8n),
agent servers, MCP servers, and RAG, with Temporal and the Python SDK driving n8n for
durable agent orchestration.
The first agent built on it is the ticket-to-MR agent: pick a ticket in a web app, approve a plan,
review the merge request the agent opens.
Workflows are version-controlled as JSON files so they can be shared with clients and colleagues.

---

## What's included

| Component         | Purpose                                                       | Ref |
|-------------------|---------------------------------------------------------------|-----|
| **n8n**           | Workflow automation engine + UI                               | [docs/n8n](docs/n8n/README.md) |
| **PostgreSQL 16** | Persistent storage for workflows, credentials, and executions | [stacks/n8n](stacks/n8n/compose.yaml) |
| **Traefik**       | Reverse proxy - serves n8n at `http://localhost` (port 80)    | [Traefik](docs/n8n/README.md#traefik-explained) |
| **Temporal**      | Dev server for durable workflows, UI at `http://localhost:8233` | [stacks/temporal](stacks/temporal/compose.yaml) |
| **Ticket agent** | Wrapper API, Temporal worker, inference gateway, agent runner and the mock services (profiles `mock` and `live`) | [stacks/ticket-agent](stacks/ticket-agent/compose.yaml) |
| **Web app**       | The ticket-to-MR UI: start a run, answer, approve, track the run list | [web](web/README.md) |
| **n8n MCP**       | Built-in and community MCP servers giving Claude access to n8n | [MCP Setup](docs/dev-env-setup.md#mcp-setup) |
| **n8n-skills**    | Claude Code skills for n8n expression syntax, node config, etc | [Skills](docs/repo-setup.md#skills) |

---

## Getting started

1. [docs/repo-setup.md](docs/repo-setup.md) - one-time: prerequisites, stack config, skills
2. [docs/dev-env-setup.md](docs/dev-env-setup.md) - bring up the stacks, connect MCP, gotchas
3. See the agent run: `./scripts/stack.sh mock up` (no network, no GPU), then `cd web && vp dev` and open http://localhost:5173
4. [docs/demo-script.md](docs/demo-script.md) - show it to someone: the live happy path, each exception story on `mock`, and the provider setups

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
│   ├── temporal/
│   │   └── compose.yaml     # Temporal dev server (gRPC :7233, UI :8233)
│   └── ticket-agent/        # Wrapper, worker, gateway, runner and mocks (./scripts/stack.sh)
├── python/                  # uv-managed Python workspace: ticket_agent (Temporal workflow), runner, gateway, mock and local backends
├── web/                     # React app for the ticket-to-MR agent (Vite+)
├── seeds/                   # Mock tickets, canned patches, file tracker and sandbox seeds
├── workflows/               # n8n workflow JSON - commit these
├── scripts/                 # stack up/down, checks, deploy, sandbox reset, skills
├── docs/
│   ├── repo-setup.md        # One-time: prerequisites, stack config, skills
│   ├── dev-env-setup.md     # Stacks up, MCP connected, gotchas
│   ├── demo-script.md       # Show the ticket-to-MR agent without narration
│   ├── agents/              # Adding a tracker, code host, harness or model
│   ├── design/              # UI user story and theme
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
