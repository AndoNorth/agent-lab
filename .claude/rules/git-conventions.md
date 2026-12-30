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

Every PR is squash merged and its title becomes the commit subject, so a commit and a PR title share one form:

```
<type>(<context>)[!]: [#N] <message>        # when a GH issue exists
<type>(<context>)[!]: [no-issue] <message>  # when no GH issue
```

- `<type>` is `feat`, `fix`, `perf`, `refactor`, `docs`, `test` or `chore`: the sections of the release notes (`docs/guides/releases.md`).
- `<context>` is the area touched, one of the lines of [`.github/title-contexts.txt`](../../.github/title-contexts.txt).
  That file is the only list: the title check reads it, so add a line there in the PR that first needs a new context.
- `!` after the context marks a breaking change, and the release notes list it first.
- `[#N]` names the issue; `[#N,#M]` names two. Never put the PR number in the bracket. The PR title has no `(#PR)` either: GitHub appends it when it writes the squash subject, and a merge that sends its own commit title must end that subject with ` (#N)`.
- Write the message for a reader of the release notes who has not seen the diff.

e.g. `feat(temporal): [#3] add Python worker for the n8n webhook activity`
e.g. `docs(infra): [no-issue] document the Traefik Docker 29 gotcha`

CI checks each PR title with `python/title_check.py` and names what is wrong; after a push to main it lists subjects not in the form.
Run it yourself: `python3 python/title_check.py title "<title>"`.

## PR + issue association

- Add `#N` in the PR body to link to an issue
- Use `Closes #N` or `Fixes #N` in the PR body to auto-close on merge
- Do NOT use `gh-N` anywhere - use GitHub-native `#N` syntax
- PR title and body format: see the `pr-format` skill
