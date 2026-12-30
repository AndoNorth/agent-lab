# Repo setup

> One-time setup after cloning: tools, config files, and Claude Code skills.
> Next: [dev-env-setup.md](dev-env-setup.md) to bring up the stacks and connect MCP.

## Prerequisites

- Docker with Compose v2
- [Node.js 18+](https://nodejs.org/) - `npx` restores skills and runs the community MCP server
- [uv](https://docs.astral.sh/uv/) - for `python/`
- [Vite+](https://viteplus.dev) (`vp`) - toolchain for `web/`
- [Claude Code](https://claude.ai/code)

```bash
docker compose version && node --version && uv --version && vp --version && claude --version
```

## Stack config

```bash
cp stacks/n8n/.env.example stacks/n8n/.env
```

Edit `stacks/n8n/.env` (gitignored):
- `GENERIC_TIMEZONE` - your timezone, e.g. `Europe/London`
- `N8N_ENCRYPTION_KEY` - `openssl rand -hex 32`. Set it before storing any credentials and never change it afterwards, or saved credentials become unreadable.

The Temporal stack needs no config.
The shared `ai-atm` network and `SFCT_INTEGRATION_KEY` for the ticket-agent stack are set up in [dev-env-setup.md](dev-env-setup.md#0-check-for-a-running-stack).

## Skills

```bash
./scripts/install-skills.sh
```

Restores the skills in `skills-lock.json` into `.claude/skills/` (gitignored).
Add or update one with `npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y`, then commit `skills-lock.json`.

## Verify hooks

```bash
./scripts/install-hooks.sh
```

Registers two git hooks in the clone's shared config, so every worktree runs them: a note at commit and a check at push of which `verify-sfct-*` domains the branch owes (see [AGENTS.md](../../AGENTS.md#testing-a-change)).
Needs git 2.54 or later. The nix dev shell runs it for you, and it is safe to run again.

## Claude Code config

Already committed, nothing to create by hand yet:
- `.mcp.json` - the two n8n MCP servers, secrets read from env vars
- `.claude/settings.json` - pre-approves those servers
- `.claude/CLAUDE.md` - symlink to `AGENTS.md`

Your secrets go in `.claude/settings.local.json` once n8n is running - see [MCP setup](dev-env-setup.md#mcp-setup).
