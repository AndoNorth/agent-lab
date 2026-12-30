# ai-atm-n8n (the software factory engine)

The engine that runs tickets through a pipeline of steps on Temporal, with n8n as the tracker and code host layer.
Tracker is GitHub issues and the code host is GitHub.
The default branch is `main`, and this card is for runs that change the engine itself.

## Read next

- `AGENTS.md` in the repo root, then `ARCHITECTURE.md`.
- `docs/guides/development.md` before changing the engine or the workspace template.
- `.claude/rules/git-conventions.md` for branch and commit names, and the `pr-format` skill for the PR title and body.

## Layout

| Path | What it is | Domain |
| ---- | ---------- | ------ |
| `python/ticket_agent/` | the wrapper, the Temporal workflow and its activities | `wrapper` |
| `python/agent_runner/` | the runner that clones, runs the harness and pushes | `agent-runner` |
| `python/inference_gateway/` | the shared model gateway and its limits | `inference-gateway` |
| `web/` | the React web app | `web` |
| `workflows/` | n8n workflows as JSON | `n8n-workflows` |
| `stacks/`, `scripts/` | the compose stacks and their tooling | `stacks-scripts` |
| `docs/` | designs, guides, glossary | `docs` |
| `workspace-template/`, `workspaces/` | the shared workspace and this layer | `workspace-template` |

## Check before handing back

These are the CI commands, with `vp install` first on the web side because a run's clone has no web dependencies.
`targets.yaml` lists them as the target's `verify` list.

```bash
cd python && uv run --frozen ruff format --check && uv run --frozen ruff check && uv run --frozen pytest
cd web && vp install && npm run fmt:check && npm test && npm run lint && npm run build
```

The slow stack checks (`scripts/check-ticket-agent.sh` and the others) need the mock stack and are run through the `verify-sfct-*` skills.

## Never

- Start, stop or rebuild the serving stack (`scripts/stack.sh ... up|down`, `docker compose up`): the guard denies it.
- Read or write `.env` files, or print `N8N_ENCRYPTION_KEY`.
- Remove Docker volumes: they hold n8n's credentials and the run history.
