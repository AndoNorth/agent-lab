# Doctor

## Sub-features

- Tool checks: docker, jq, curl, openssl, git.
- Env name checks: which of the variables the scripts read are set, never their values.
- A refusal when a Claude subscription token (`CLAUDE_CODE_OAUTH_TOKEN`) is in the environment, because the runner must never use one.
- Ownership: the stack was started by this skill, and each port of the block is published by a container of that stack.
- Product health: the profile, the backends, the wrapper, the mock service, the gateway, the Temporal UI, and at least ten active workflows.
- MCP: the instance MCP server and n8n-community each answer a tool list through `mcp.sh` (n8n-community is skipped when `npx` is missing).
- `--web`: `web/node_modules`, node, Playwright, the Chromium binary, `chrome-devtools-axi`, and the web app (its working directory, its page, its `/webhook` proxy).
- `--browser`: just the browser tooling.
- Info lines such as the number of runs that are not finished.

## How to get to it (user POV)

There is no owner equivalent: the owner looks at the n8n UI and `docker ps`.

```bash
$S/doctor.sh [--no-stack] [--web] [--browser]
```

## Driving it with the harness

Read the last line.
`doctor: worth driving` means every check passed.
`doctor: NOT worth driving, fix the FAIL lines first` means at least one `FAIL` line says what to fix, for example `FAIL  port 23833 (wrapper) is not published by a container of this stack`.
The doctor changes nothing, so it is safe to run at any time, including while another run is going.

## Gotchas

- `--no-stack` skips every stack check and is the one to use before the first launch.
- Only a `FAIL` line fails the verdict: `ok` and `info` lines do not.
- The doctor trusts the record in `stack/owned.env`: a stack someone else started with the same project name is reported, not adopted.
