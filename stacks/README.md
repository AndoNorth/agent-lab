# Stacks

What runs when the factory is up.
The concept (control plane, execution plane) is in [ARCHITECTURE.md](../ARCHITECTURE.md), and this page is the running system: the three Docker Compose stacks, their ports and where their config lives.
`scripts/stack.sh` starts all three with one profile (see [scripts/README.md](../scripts/README.md)).
The step-by-step bring-up is in [docs/guides/dev-env-setup.md](../docs/guides/dev-env-setup.md).

## Ports

Every published port is bound to 127.0.0.1 only.

```
http://localhost          Traefik (port 80), n8n UI and webhooks
http://localhost:8081     Traefik dashboard (inspect routing)
http://localhost:5678     n8n direct access (fallback)
localhost:7233            Temporal gRPC (stacks/temporal, independent of n8n)
http://localhost:8233     Temporal UI
http://localhost:8100     ticket-agent wrapper API (stacks/ticket-agent)
http://localhost:8400     inference gateway: every model call, token ledger, limits (stacks/ticket-agent)
```

## The three stacks

| Stack | Directory | Holds |
| ----- | --------- | ----- |
| n8n | `stacks/n8n/` | n8n (workflow engine, UI, webhook server), PostgreSQL 16 (workflow and credential database), Traefik v3.6 (reverse proxy, port 80 to n8n) |
| Temporal | `stacks/temporal/` | The Temporal dev server (SQLite), for durable workflows |
| Ticket agent | `stacks/ticket-agent/` | The wrapper API, the Temporal worker, the agent runner and the inference gateway, plus services chosen by profile |

The stacks share one Docker network, `ai-atm`.
`scripts/stack.sh up` creates it when it is missing, and `down` removes that network again once no container is on it.
To run the compose files by hand, create it once with `docker network create ai-atm`; `stack.sh down` leaves a network made that way.

## Profiles

`scripts/stack.sh <profile> up` picks the profile and the env files for all three stacks.

| Profile | Adds |
| ------- | ---- |
| `live` | A local Ollama and the GitHub sandbox repo (`--profile host-ollama` reaches an Ollama on the host instead). With `SFCT_MOCK_DISPATCH_KEY`, `SFCT_DISPATCH_CLAUDE=real` and Claude models the stand-in dispatch host runs the real `claude` on a person's own token, and the compose Ollama is left out |
| `mock` | GitHub-shaped fakes (`mock-apis`) and a bare git remote, so nothing needs a network or a GPU |
| `file-tracker` | Tickets in a json or yaml file (`SFCT_TRACKER_BACKEND=file`), served by `local-backend` |
| `local-git` | A bare repo and an MR record per branch (`SFCT_CODEHOST_BACKEND=local`), served by `local-backend` |
| `jira-tracker` | Tickets from JIRA through `acli`, read-only (`SFCT_TRACKER_BACKEND=jira`), served by `jira-tracker` |
| `dispatch` | Opt-in with `SFCT_MOCK_DISPATCH_KEY` (on live only with `SFCT_DISPATCH_CLAUDE=real`): a stand-in dispatch host (sshd, git, `hc`, a fake `claude`, or the runner's own with `SFCT_DISPATCH_CLAUDE=real`) the `hc_dispatch` harness runs against, see [platform-provisioning.md](../docs/guides/platform-provisioning.md#trying-the-dispatch-path-with-no-lab-host) |

`stack.sh` adds `file-tracker`, `local-git` and `jira-tracker` for you from the backend settings.
The backends are described in [workflows/backends/README.md](../workflows/backends/README.md).

## Config

Each stack has a `compose.yaml` and, for the profiles, a `live.env` and a `mock.env`.
Credentials and secrets are in `stacks/n8n/.env`, which is gitignored: never commit it.
The `N8N_ENCRYPTION_KEY` in it must never change once credentials are stored, or every saved credential becomes unreadable.
