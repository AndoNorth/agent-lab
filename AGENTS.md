# agent-lab - agent context

## Purpose

agent-lab runs coding agents as durable, reviewable runs.
A ticket goes through a pipeline of steps on Temporal, with n8n as the tracker and code host layer, and a person answers questions and approves at gates.
Ticket to merge request is the first pipeline, not the name of the system.
n8n workflows are version-controlled as JSON in `workflows/`, and Temporal with the Python SDK (`python/`) drives them for durable agent automation.

Start at [README.md](README.md), then [ARCHITECTURE.md](ARCHITECTURE.md) for the concept and the planes.

---

## Architecture

- The concept, the short-term target (one VM, no sandbox) and the long-term goal: [ARCHITECTURE.md](ARCHITECTURE.md).
- What runs, the ports, the three stacks, the profiles and where config lives: [stacks/README.md](stacks/README.md).
- The phases a run moves through and the artifacts each owes: [docs/system-design/sdlc/](docs/system-design/sdlc/README.md).
- The project's own terms, and which word to use when one has several senses: [docs/glossary.md](docs/glossary.md).
- Setup: [docs/guides/repo-setup.md](docs/guides/repo-setup.md) (one-time repo setup, skills), then [docs/guides/dev-env-setup.md](docs/guides/dev-env-setup.md) (stacks up, MCP connected, gotchas).
- Day-to-day development, the engine and workspace rules and the commands: [docs/guides/development.md](docs/guides/development.md).
- Adding a tracker, code host, harness or model: [docs/guides/adding-a-provider.md](docs/guides/adding-a-provider.md).
  Bringing up a new platform: [docs/guides/platform-provisioning.md](docs/guides/platform-provisioning.md).

---

## Git and PRs

Branch, worktree and commit conventions: `.claude/rules/git-conventions.md`.
PR title and body format: `.claude/skills/pr-format/SKILL.md` (use it before any `gh pr create`).
Release notes are generated from PR titles into GitHub Releases: [docs/guides/releases.md](docs/guides/releases.md).

Open issues carry one `theme:` label.
`theme: security` is tokens, credentials and least privilege.
`theme: usage-cost` is the Claude cost ledger and limits.
`theme: ui` is the Start page and run page.
`theme: factory` is the pipeline, roster, workspace and validation steps.

---

## Repo map

Each directory with a README is described there, and the rest are described here.

- [python/](python/): the wrapper, Temporal workflow and activities (`ticket_agent`), the agent runner, the inference gateway and the mock APIs.
  The trackers are [python/jira_tracker/](python/jira_tracker/README.md) and [python/local_backend/](python/local_backend/README.md).
- [web/](web/README.md): the React web app.
- [workflows/](workflows/): n8n workflows, with the per-backend ones described in [workflows/backends/](workflows/backends/README.md).
- [stacks/](stacks/README.md) and [scripts/](scripts/README.md): the stack definitions and the tooling that runs them (`scripts/stack.sh`).
- [workspace-template/](workspace-template/README.md): the AI workspace the factory dispatches agents into (agents, pipelines, preflight), copied and filled in per environment.
- [workspaces/agent-lab/](workspaces/agent-lab/README.md): this repo's own layer on the template, built into a deployed copy by `scripts/build-workspace.sh`.
- `seeds/`: data the mock and local stacks start from.
- [evals/harness-bench/](evals/harness-bench/README.md): a benchmark that is meant to be rerun against other harnesses and models.
- [docs/](docs/README.md): `system-design/` for feature designs, `guides/` for how-tos, `diagrams/` for the draw.io diagrams, `archive/` for material kept for reference only.
- `.claude/`: skills (including the `verify-sfct-*` ones below), rules and hooks for working in this repo.

Before changing the engine or the workspace template, read [docs/guides/development.md](docs/guides/development.md).

---

## Testing a change

Prove a change works with the `verify-sfct-*` skills before opening a PR.
Start with `.claude/skills/verify-sfct-shared/SKILL.md`: it starts an isolated copy of the mock stack on spare ports
(never touching a stack it did not start), runs a domain verifier, and keeps redacted evidence.
`.claude/skills/verify-sfct-shared/scripts/list-domains.sh` lists the domains:

| Domain | Proves |
|--------|--------|
| `verify-sfct-ports` | tracker and code host operations against the port contract |
| `verify-sfct-workflow` | a run end to end, on the mock and the local backends |
| `verify-sfct-dispatch` | a run through the `hc_dispatch` harness on a stand-in dispatch host, with no account and no Claude token, or with `--real-claude` one real session on your own token |
| `verify-sfct-web` | the web app in a real browser, with Playwright and chrome-devtools-axi |
| `verify-sfct-guardrails` | env names, credentials, budget, retries, limits, worker offline |
| `verify-sfct-sandbox` | the live profile against the GitHub sandbox repo (owner's machine only) |
| `verify-sfct-workspace` | the AI workspace template in `workspace-template/` and the layer in `workspaces/`, with no stack |
| `verify-sfct-lab` | a running lab UI in a real browser, read-only (needs `SFCT_VERIFY_WEB_URL`) |

Run one with `.claude/skills/verify-sfct-shared/scripts/run.sh <domain>`.

Paths are tagged in `.gitattributes`: `area=` is an id of `workspaces/agent-lab/domains.yaml` and `verify=` the domains a change owes.
`scripts/verify-owed.sh` reads them for the branch against `origin/main` and says what is owed and whether a passing run still covers it; web and dispatch also need a screenshot.
`verify=diagrams` on `docs/diagrams/` owes SVG exports drawn from the current `.drawio` sources and embeds that name real exports: the script checks that itself, and `scripts/export-diagrams.sh` regenerates them ([docs/diagrams/README.md](docs/diagrams/README.md)).
Run `scripts/install-hooks.sh` once per clone (the nix shell does it) so a commit prints the note and a push stops until each owed run passes.
`SKIP=verify-owed git push` pushes unproven on purpose, and `tmp/*` branches are never stopped.
`scripts/verify-owed.sh --markdown` prints the Test plan lines for the PR.
The UI drivers launch a private Chromium by default.
Set `SFCT_VERIFY_CDP_URL` to drive a real browser that is already running with remote debugging on, see "Which browser" in the shared skill.

---

## Claude + n8n Integration

### n8n MCP Servers
Two servers are configured in `.mcp.json`, with secrets read from the gitignored
`.claude/settings.local.json` `env` block. Setup steps live in
[docs/guides/dev-env-setup.md - MCP Setup](docs/guides/dev-env-setup.md#mcp-setup).

- `n8n-mcp`: n8n's built-in instance MCP server at `http://localhost/mcp-server/http`. On n8n 2.4.4 it serves
  only `search_workflows`, `get_workflow_details` and `execute_workflow`, and a workflow needs `availableInMCP`
  to appear. It cannot create, edit, validate or publish workflows
  ([docs/guides/agent-setup.md](docs/guides/agent-setup.md) has the detail).
- `n8n-community`: `czlonkowski/n8n-mcp` via `npx`. Tools are `n8n_*` (`n8n_create_workflow`,
  `n8n_update_partial_workflow`, `n8n_autofix_workflow`) plus `search_nodes`, `get_node`,
  `search_templates`, `validate_node`. The skills in `.claude/skills/` are written against these names.
  It needs `WEBHOOK_SECURITY_MODE=moderate` to reach localhost, which `.mcp.json` sets.

Build and change workflows with `n8n-community` or the REST API; use `n8n-mcp` to find, read and run them.
An agent session that does not load `.mcp.json` can use `.claude/skills/verify-sfct-shared/scripts/mcp.sh` against the
isolated copy (see that skill's MCP section).
Both need the n8n stack running. Always validate a workflow before publishing it.

### n8n Skills
Skills from czlonkowski/n8n-skills live in `.claude/skills/` and auto-activate when you work
on n8n workflows (expression syntax, node configuration, workflow patterns, validation,
Code node JS/Python, agents, error handling, subworkflows, and more).
They are not tracked in git: `skills-lock.json` is the manifest.

Restore after a fresh checkout (see [docs/guides/repo-setup.md](docs/guides/repo-setup.md#skills)):
```
./scripts/install-skills.sh
```

Add or update a skill, then commit `skills-lock.json`:
```
npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y
```

---

## Safety Rules

- Never edit workflows that are actively being used in production directly via API.
  Always deactivate first, edit, validate, then reactivate.
- The `N8N_ENCRYPTION_KEY` in `.env` must never change once credentials are stored -
  it will make all saved credentials unreadable.
- Credentials (JIRA tokens, GitLab PATs, API keys) are stored encrypted in PostgreSQL
  and never appear in exported workflow JSON files.
