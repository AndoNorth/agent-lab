# Agent setup

> Connect a coding agent (Claude Code) to the local n8n and Temporal stacks, and prove it works.
> Needs [dev-env-setup.md](dev-env-setup.md) done first (stacks up, `stacks/n8n/.env` filled in).
> Takes about five minutes.

## What the agent gets

| Server | Tools | Use it for |
|---|---|---|
| `n8n-mcp` (n8n's built-in instance MCP server) | `search_workflows`, `get_workflow_details`, `execute_workflow` | Finding workflows, reading them, running them |
| `n8n-community` ([czlonkowski/n8n-mcp](https://github.com/czlonkowski/n8n-mcp) through `npx`) | `n8n_*` management tools, node docs, templates, validation | Building and changing workflows, looking up nodes |
| n8n REST API (`/api/v1`) | everything the editor can do | Fallback for building workflows when `n8n-community` is not connected |

`n8n-mcp` can inspect and run workflows. It cannot create, edit, validate or publish them.
Older notes (`docs/guides/n8n.md`, `docs/guides/development.md`) said it can; they now say otherwise.
Building a workflow needs `n8n-community` or the REST API.
`n8n-community` needs `WEBHOOK_SECURITY_MODE=moderate` in its env block (`.mcp.json` sets it): version 2.109.0 refuses localhost in its default strict SSRF mode.
The isolated copy of `.claude/skills/verify-sfct-shared` needs none of this by hand: `scripts/bootstrap-n8n-owner.sh` turns on instance-level MCP and saves the token, and the skill's `mcp.sh` talks to both servers (see its MCP section).

## 1. Two different tokens

The most common setup mistake is mixing these up.

| Name | Where to create it in n8n | Used by |
|---|---|---|
| `N8N_MCP_TOKEN` | Settings, Instance-level MCP: enable it, copy the token | `n8n-mcp` |
| `N8N_API_KEY` | Settings, n8n API: create an API key | `n8n-community`, `scripts/smoke-test-n8n.sh` |

Put both in `.claude/settings.local.json` (gitignored):

```json
{
  "env": {
    "N8N_MCP_TOKEN": "<token only, no Bearer prefix>",
    "N8N_API_KEY": "<REST API key>"
  }
}
```

A "jwt malformed" error from `n8n-mcp` means the wrong token was pasted there, or it has stray quotes or spaces.

## 2. Connect

1. Restart Claude Code, or run `/mcp` and reconnect each server.
2. Check the result:

   ```bash
   claude mcp list | grep n8n
   ```

   Both servers should say `Connected`.
   `n8n-community` is optional. The REST API covers it.

## 3. Run the smoke test

The script builds a throwaway webhook workflow through the REST API, calls it, and deletes it.

```bash
./scripts/smoke-test-n8n.sh
```

A healthy run looks like this:

```
  PASS  REST API accepts the API key
  PASS  workflow created (id ...)
  PASS  workflow activated
  PASS  webhook with the right key returns 200 and echoes the body
  PASS  nodes can read $env (SFCT_MOCK_JIRA_URL = http://mock-apis:8000/jira)
  PASS  a wrong key is rejected with 401
  PASS  a missing key is rejected with 401
All checks passed.
```

What each check proves:

| Check | Proves |
|---|---|
| REST API accepts the API key | `N8N_API_KEY` is valid and n8n is reachable |
| created and activated | A workflow can be built and published from outside the editor |
| right key returns 200 | Webhooks work through Traefik on port 80 |
| nodes can read `$env` | `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` is applied |
| wrong or missing key returns 401 | The `X-Integration-Key` pattern works |

The key checks need `SFCT_INTEGRATION_KEY` in `stacks/n8n/.env`.
Without it the script skips them and says so.
A `WARN` about `SFCT_MOCK_ADMIN_URL` means n8n was started from an older compose file. Recreate it (see Troubleshooting).

## 4. Test the MCP tools

Run the script with `--keep` so the workflow stays:

```bash
./scripts/smoke-test-n8n.sh --keep
```

Then give your agent these three instructions, one at a time:

1. "Use the n8n MCP to search workflows for `n8n-smoke-test`." Expected: one workflow with five nodes.
2. "Show me the details of that workflow." Expected: the webhook trigger with path `smoke-test`.
3. "Execute that workflow with a webhook body of `{"via": "mcp"}`." Expected: `success: true`, ending at the `Respond 401` node, because the MCP call sends no integration key.

When you are done, remove the workflow:

```bash
./scripts/smoke-test-n8n.sh --clean
```

If step 1 returns no workflows, the workflow is not exposed to the MCP.
The script sets `availableInMCP` for you, and an isolated copy deploys every workflow with it set (`SFCT_N8N_MCP_EXPOSE=1`, which `stack.sh` sets only for an isolated mock copy (`SFCT_STACK_SUFFIX` set, mock profile)).
On your own stack `execute_workflow` runs a workflow with its real effects, so `deploy-workflows.sh` leaves the setting off unless you export that variable.
For your own workflows, enable MCP access in the workflow settings in the n8n editor.

## 5. Check Temporal

```bash
docker compose -f stacks/temporal/compose.yaml exec -T temporal \
  temporal operator cluster health --address localhost:7233   # SERVING
docker exec n8n-compose-n8n-1 sh -c 'nc -zw3 temporal 7233 && echo reachable'
```

The second command proves containers on the shared `ai-atm` network can reach Temporal by name.
If the network is missing, create it once with `docker network create ai-atm`.

## Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `n8n-mcp` fails with 401 "jwt malformed" | The REST API key was used as the MCP token, or the value has quotes or spaces | Copy the token from Settings, Instance-level MCP. Restart Claude Code. |
| `n8n-community` shows `CONNECTION_CLOSED` | A corrupt npx cache (`ENOTEMPTY` when run by hand) | Delete the matching `~/.npm/_npx/<hash>` directory and reconnect. The REST API works meanwhile. |
| Smoke test: "REST API returned 401" | Wrong or missing `N8N_API_KEY` | Create a new key in Settings, n8n API. |
| Smoke test: webhook returns 404 "not registered" | The workflow is not active, or its webhook node has no `webhookId` | Activate it. Workflows built through the API need a `webhookId` on the webhook node. |
| Smoke test: `$env.SFCT_MOCK_JIRA_URL` is empty | n8n blocks `$env` in nodes, or was started from an older compose file | Check `N8N_BLOCK_ENV_ACCESS_IN_NODE=false` in `stacks/n8n/compose.yaml`, then recreate n8n. |
| `http://localhost` returns 504, `:5678` works | Traefik picked the wrong Docker network, because n8n is on two networks | The n8n service needs the label `traefik.docker.network=n8n-compose_default`. |
| Traefik will not start, "port is already allocated" | Host port 8080 is used by something else | The dashboard is published on 8081 (`http://localhost:8081`). |
| `docker compose` says `SFCT_INTEGRATION_KEY must be set` | The key is missing from the `.env` file | Add `SFCT_INTEGRATION_KEY` (`openssl rand -hex 24`) to `stacks/n8n/.env` and `stacks/ticket-agent/.env`. Both must match. |

Recreate n8n after changing its compose file or `.env`:

```bash
docker compose -f stacks/n8n/compose.yaml up -d
```

In a git worktree the gitignored `.env` is not present.
Pass the main checkout's file instead:

```bash
docker compose --env-file <main checkout>/stacks/n8n/.env -f stacks/n8n/compose.yaml up -d
```
