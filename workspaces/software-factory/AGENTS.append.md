
### This repo: the software factory engine

This workspace works on the factory's own repo, `ai-atm-n8n`, with GitHub issues as the tracker and GitHub as the code host.

- Read the repo's own `AGENTS.md` first, then `docs/guides/development.md` before touching the engine or the workspace template.
- Branches, worktrees and commit messages follow `.claude/rules/git-conventions.md` in that repo.
- A pull request's title and body follow its `pr-format` skill (`.claude/skills/pr-format/SKILL.md`).
- Before you hand back, run the target's `verify` commands from `targets.yaml`, which are the CI commands plus `vp install` for the web dependencies, a clone has none.
- Never start or stop the serving stack, read `.env` files or `N8N_ENCRYPTION_KEY`, or remove Docker volumes. The guard denies these.
