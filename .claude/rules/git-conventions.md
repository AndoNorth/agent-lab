# Git Conventions

## Worktree rule

Worktrees live inside `.worktrees/<type>/<slug>`

e.g. `.worktrees/feat/temporal-python-poc`
e.g. `.worktrees/fix/traefik-docker-api`

## Branch naming rule

Branches follow `<type>/<slug>`

e.g. `feat/temporal-python-poc`
e.g. `fix/traefik-docker-api`

## Commit message format

```
<type>(<context>): [#N] <message>       # when a GH issue exists
<type>(<context>): [no-issue] <message> # when no GH issue
```

`<type>` is `feat`, `fix`, `docs`, `chore`, `refactor` or `test`.
`<context>` is the area touched: `n8n`, `temporal`, `python`, `web`, `mcp`, `skills`, `docs`, `infra`.

e.g. `feat(temporal): [#3] add Python worker for the n8n webhook activity`
e.g. `docs(infra): [no-issue] document the Traefik Docker 29 gotcha`

## PR + issue association

- Add `#N` in the PR body to link to an issue
- Use `Closes #N` or `Fixes #N` in the PR body to auto-close on merge
- Do NOT use `gh-N` anywhere - use GitHub-native `#N` syntax
- PR title and body format: see the `pr-format` skill
