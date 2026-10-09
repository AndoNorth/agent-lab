# Dev environment setup

> Scope: local Docker Compose stacks only (`stacks/n8n`, `stacks/temporal`).
> Follow top to bottom the first time; skip what is already done.
> Check [Gotchas](#gotchas) before assuming something is broken.

## Prerequisites

- Docker with Compose v2
- [Node.js 18+](https://nodejs.org/) - `npx` restores skills and runs the community MCP server
- [uv](https://docs.astral.sh/uv/) - for `python/`
- [Claude Code](https://claude.ai/code)

## 0. Check for a running stack

```bash
docker ps --format '{{.Names}}' | grep -E 'n8n|temporal'
```

Both stacks are independent; start only what you need.

## 1. n8n stack

```bash
cp stacks/n8n/.env.example stacks/n8n/.env
```

Edit `stacks/n8n/.env`:
- `GENERIC_TIMEZONE` - your timezone, e.g. `Europe/London`
- `N8N_ENCRYPTION_KEY` - `openssl rand -hex 32`. Set it before storing any credentials and never change it afterwards, or saved credentials become unreadable.

```bash
docker compose -f stacks/n8n/compose.yaml up -d
```

Open http://localhost and create your account.
Direct access without Traefik: http://localhost:5678.

## 2. Temporal stack

```bash
docker compose -f stacks/temporal/compose.yaml up -d
```

gRPC on `localhost:7233`, UI on http://localhost:8233, namespace `default`.
SQLite-backed dev server, data persists in the `temporal_data` volume.

## 3. Skills

```bash
./scripts/install-skills.sh
```

Restores the skills in `skills-lock.json` into `.claude/skills/` (gitignored).
Add or update one with `npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y`, then commit `skills-lock.json`.

## MCP Setup

Two servers in `.mcp.json` (committed, no secrets), pre-approved by `.claude/settings.json`.
Secrets come from the `env` block of `.claude/settings.local.json` (gitignored).

| Server          | What it is                                                                   | Secret          |
|-----------------|------------------------------------------------------------------------------|-----------------|
| `n8n-mcp`       | n8n's built-in instance MCP server (primary)                                 | `N8N_MCP_TOKEN` |
| `n8n-community` | [czlonkowski/n8n-mcp](https://github.com/czlonkowski/n8n-mcp) via `npx`       | `N8N_API_KEY`   |

1. In n8n, **Settings → Instance-level MCP**: enable MCP access and copy the token.
2. Optional, for `n8n_*` management tools: **Settings → n8n API**, create a key.
   Without it `n8n-community` still serves node docs, templates and validation.
3. Create `.claude/settings.local.json`:

   ```json
   {
     "env": {
       "N8N_MCP_TOKEN": "<token only, no Bearer prefix>",
       "N8N_API_KEY": "<optional REST API key>"
     }
   }
   ```

4. Restart Claude Code, then check `claude mcp list` - both servers should show `Connected`.

The skills in `.claude/skills/` use the `n8n-community` tool names (`n8n_*`).
Use `n8n-mcp` to build and run workflows, `n8n-community` for node docs and autofix.

## Daily commands

```bash
docker compose -f stacks/n8n/compose.yaml logs -f n8n   # follow n8n logs
./scripts/export-workflows.sh                           # n8n -> workflows/
./scripts/import-workflows.sh                           # workflows/ -> n8n
```

## Gotchas

**`http://localhost/` returns 404 but `:5678` works.**
Traefik cannot read the Docker socket.
`traefik:v3.0` is rejected by Docker 29 ("client version 1.24 is too old"), so the stack uses `traefik:v3.6`.
Check `docker compose -f stacks/n8n/compose.yaml logs traefik`.

**`n8n-mcp` shows `Failed to connect ... HTTP 401`.**
`N8N_MCP_TOKEN` is missing or wrong.
Claude Code reads `settings.local.json` `env` at startup, so restart it after editing.
A `Missing environment variables` warning in `claude mcp list` confirms the variable is unset.

**Volumes disappeared after moving or renaming a stack directory.**
Compose derives the project name from the directory.
The n8n stack pins `name: n8n-compose` to keep its existing volumes.
Do not remove that line without migrating the data.

**Temporal exits with `unable to open database file`.**
The image runs as the non-root `temporal` user.
The data volume must mount over `/home/temporal`, which the image owns; a fresh volume mounted elsewhere is root-owned.
Recreate with `down -v` after fixing the mount.

## Cleanup

```bash
docker compose -f stacks/n8n/compose.yaml down        # keeps data
docker compose -f stacks/temporal/compose.yaml down   # keeps data
# down -v wipes that stack's volumes (n8n: accounts, workflows, credentials)
```
