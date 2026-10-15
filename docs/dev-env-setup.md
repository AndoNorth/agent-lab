# Dev environment setup

> Bring up the local stacks and connect MCP, ready for the Python SDK work.
> Scope: local Docker Compose stacks only (`stacks/n8n`, `stacks/temporal`, `stacks/ticket-agent`).
> Needs [repo-setup.md](repo-setup.md) done first (prerequisites, `stacks/n8n/.env`, skills).
> Check [Gotchas](#gotchas) before assuming something is broken.

## 0. Check for a running stack

```bash
docker ps --format '{{.Names}}' | grep -E 'n8n|temporal'
```

All stacks share the `ai-atm` Docker network, and n8n must be running before `./scripts/deploy-workflows.sh`.
Create the network once, and set the shared integration key before the first start:

```bash
docker network create ai-atm
openssl rand -hex 24    # put this as INTEGRATION_KEY in stacks/n8n/.env
```

Use the same value as `INTEGRATION_KEY` in `stacks/ticket-agent/.env` (section 3).

## 1. n8n stack

```bash
docker compose -f stacks/n8n/compose.yaml up -d
```

Open http://localhost and create your account on first run.
Direct access without Traefik: http://localhost:5678.

## 2. Temporal stack

```bash
docker compose -f stacks/temporal/compose.yaml up -d
```

gRPC on `localhost:7233`, UI on http://localhost:8233, namespace `default`.
SQLite-backed dev server, data persists in the `temporal_data` volume.

## 3. Ticket-agent stack

Runs the mock APIs, the Temporal worker and the wrapper API.
It needs the shared network and an `INTEGRATION_KEY` that matches `stacks/n8n/.env`.

```bash
cp stacks/ticket-agent/.env.example stacks/ticket-agent/.env   # then set INTEGRATION_KEY
docker compose -f stacks/ticket-agent/compose.yaml up -d --build
./scripts/deploy-workflows.sh                      # n8n workflows from workflows/
./scripts/check-ticket-agent.sh                    # end-to-end check through n8n
```

The deploy script creates the `Integration Key` credential once and finds it again through the workflows that reference it.
To rotate the key, delete the credential and the workflows that reference it, then rerun the deploy script.
Alternatively, change the credential value in the n8n editor.
Deleting only the credential is not enough, because the script would still find the old id on the deployed workflows.
A failed first deploy can leave a duplicate credential, so delete the extras in the n8n editor.

## 4. Web app

```bash
cd web
vp install
vp dev             # http://localhost:5173, proxies /webhook to http://localhost
vp test run
```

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

4. Restart Claude Code.

The skills in `.claude/skills/` use the `n8n-community` tool names (`n8n_*`).
Use `n8n-mcp` to build and run workflows, `n8n-community` for node docs and autofix.

Step-by-step agent setup, a smoke test script and troubleshooting are in [agent-setup.md](agent-setup.md).

## Ready check

```bash
curl -s http://localhost:5678/healthz                   # {"status":"ok"}
docker compose -f stacks/temporal/compose.yaml exec -T temporal \
  temporal operator cluster health --address localhost:7233   # SERVING
claude mcp list | grep n8n                              # both: Connected
./scripts/check-ticket-agent.sh                         # All checks passed.
```

## Daily commands

```bash
docker compose -f stacks/n8n/compose.yaml logs -f n8n   # follow n8n logs
./scripts/export-workflows.sh                           # n8n -> workflows/
./scripts/import-workflows.sh                           # workflows/ -> n8n
```

Do not use export or import for the ticket-agent workflows (`api-*`, `int-*`, `lib-*`).
Export writes `<id>.json` files with resolved ids next to the placeholder files.
Import would load the `__CRED_INTEGRATION_KEY__` placeholder files as broken duplicates.
Copy editor changes back into `workflows/*.json` by hand, with the placeholders restored, and deploy with `./scripts/deploy-workflows.sh`.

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
