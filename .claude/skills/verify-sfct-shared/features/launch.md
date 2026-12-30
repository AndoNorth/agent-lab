# Launch

## Sub-features

- The isolated mock stack: n8n, Postgres, Temporal, the wrapper, the mock service, the inference gateway and the worker, started by `scripts/stack.sh mock up` with a per-checkout suffix and port block.
- Backend choice: GitHub tracker and code host served by the mock service (default), or the file tracker and local code host (`--backends local`, no account).
- The copy's n8n owner, API key and instance MCP token, kept in `stacks/.n8n-api-key<suffix>` and `stacks/.n8n-mcp-token<suffix>`; `mcp.sh` uses them.
- The web app's dev server on its own port, proxied to this copy's n8n (`--web`).
- The ownership record `stack/owned.env` that every later command checks.
- Fresh env files: `stack/n8n.env` and `stack/agent.env` made from the `.env.example` files with random keys, mode 600.

## How to get to it (user POV)

The owner does this by hand with `./scripts/stack.sh mock up` and `cd web && npm run dev`.
Here:

```bash
S=.claude/skills/verify-sfct-shared/scripts
$S/launch.sh                    # mock tracker and code host
$S/launch.sh --backends local   # file tracker, local code host
$S/launch.sh --web              # also the web app
```

The product is then at `$SFCT_N8N_URL` (n8n) and `$SFCT_VERIFY_WEB_URL` (the web app), both printed by `source $S/env.sh`.

## Driving it with the harness

`launch.sh` is idempotent: a healthy stack with the same backends is reused, and a different backend choice recreates the Temporal volume (`stack.sh` refuses while a run is open, so cancel it first).
A domain's `prepare.sh` calls it, so `run.sh <domain>` needs no manual launch.
The start is confirmed by `/webhook/profile` answering with the requested tracker and code host.

## Gotchas

- It refuses to start when a compose project of the copy exists without a record, or a port of the block is in use by a process it did not start.
  The message names the project or the port and the pid.
  Set `SFCT_VERIFY_ID` or `SFCT_VERIFY_PORT_BASE` to use another copy.
- It refuses any profile but `mock`.
  The live profile belongs to the sandbox skill.
- A cold start takes about 30 seconds, and the first start also builds the images.
- The web app needs `web/node_modules`: run `cd web && npm ci` once.
- `launch.sh` exports `SFCT_RATE_CAP_PER_HOUR=50`, because the check scripts start more runs than the default hourly cap of 5 allows.
