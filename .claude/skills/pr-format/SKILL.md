---
name: pr-format
description: Use when opening or editing a pull request in this repo (gh pr create / gh pr edit) - defines the required PR title and body format. Trigger on "open a PR", "create the PR", "PR isn't in the right format", or before any gh pr create call.
---

# PR Format

This repo's PRs follow a fixed title and body shape. Before calling
`gh pr create`, or if a PR needs reformatting after the fact with
`gh pr edit`, match this structure. When in doubt, check the most recent
well-formed PR for the current convention:

```bash
gh pr list --state all --limit 5
gh pr view <N> --json title,body
```

## Who owns what

Two delivery paths produce a PR, and each has one owner for the body and the screenshots.
`.claude/skills/verify-sfct-shared/reporting-evidence.md` states the same table, the owner of the body at each point, and the finalization pass below.

| | Plain PR (`gh-axi pr create`, no pipeline) | Full no-mistakes pipeline (`git push no-mistakes`) |
| --- | --- | --- |
| Body | The worker, to the shape below | The pipeline rewrites it (Intent, What Changed, Risk Assessment, Testing, Pipeline), then the worker adds one `## Validation` section after checks pass |
| Evidence | `## Test plan` | `## Validation`, the authoritative record |
| Screenshots | The worker, with `publish-evidence.sh` | The pipeline uploads its own; the worker reuses those links |
| Title | The worker, in the form below | The worker, in the form below |

- On the pipeline path, do not hand-edit the generated sections while a run is active, and never reflow them afterwards.
  A Summary and Test plan stacked on the generated body leaves two bodies in one PR: the evidence goes in `## Validation`.
- The finalization pass: after `checks-passed`, one edit appends `## Validation` below the generated sections, with the commit SHA checked, the checklist of what ran and the proof.
  Nobody pushes after it, because a later push hands the body back to the pipeline and the section must be added again.
  Before you report done and before the merge step, read the live body and confirm the section is still there.
  The steps are in `reporting-evidence.md`.
- Evidence goes in the body, never in a comment: a squash merge takes the PR title and body, so a comment is lost from history and can disagree with the body.
- The generated body still follows the one rule of `reporting-evidence.md`: nothing in the PR is a local file or path.
  If a generated table names a local file, leave the generated text alone and paste the content in `## Validation`.
- The title is always the worker's job: the pipeline does not write it. Set it with the form above when the PR is created.

## Title

```
<type>(<context>)[!]: [#<issue-number>] <message>
```

The title is the release note: the repo squash merges, takes the PR title as the commit subject and the PR body as its message.
`.claude/rules/git-conventions.md` defines the form, the types (`feat`, `fix`, `perf`, `refactor`, `docs`, `test`, `chore`) and the contexts, which are the lines of `.github/title-contexts.txt`.

- The bracket carries the issue number, or `[no-issue]`. It never carries the PR number: GitHub adds `(#PR)` when it writes the squash subject, and a merge that sends its own commit title must end it with ` (#N)`.
- The title is therefore known when you create the PR, with no second edit once the number exists.
- The `PR title` check in CI runs `python/title_check.py` on every PR, again when the title is edited, and names what is wrong.
  Run it before creating the PR: `python3 python/title_check.py title "<title>"`.
  `.claude/skills/verify-sfct-shared/scripts/check-mr-body.sh --title "<title>"` runs the same title check.
- Self-assign the PR (`gh pr create --assignee @me` or
  `gh pr edit <N> --add-assignee @me` after creation).

## Body

This is the shape of a plain PR.
On the pipeline path the generated body replaces it, and `## Validation` carries the proof.
Three sections, in this order. Omit a section only if it's genuinely
empty (e.g. no notable decisions worth recording) - don't pad with filler
to keep the section present.

### `## Summary`

- First line: `Closes #<issue-number>.` followed by one sentence on what
  this PR delivers and why (the "so what", not a changelog entry).
- Then a bullet list of what changed, one bullet per meaningful piece of
  work - not one bullet per file or per commit.

### `## Notable decisions`

Judgment calls a reviewer would otherwise have to reconstruct from the
diff: rejected alternatives, deferred follow-ups (tag which future
issue/ticket owns them), anything ruled on without asking mid-implementation.
Skip this section entirely if there's nothing non-obvious to record.

### `## Test plan`

This section applies to a plain PR.
On the pipeline path the generated Testing section takes its place, and the worker's proof goes in `## Validation` (see above).

A checklist of what was actually verified, checked off (`- [x]`) because
it already happened - not a TODO list for the reviewer to run. Each line
names the concrete command or verification, not a vague claim.
Proof is embedded or pasted, never a local file or path: see
`.claude/skills/verify-sfct-shared/reporting-evidence.md`, and lint the body with
`check-mr-body.sh <body-file>` before opening the PR:

```
- [x] Python tests pass (`uv run pytest`, 4/4)
- [x] Stack check: `claude mcp list` shows both n8n servers Connected
- [x] Manual verification: <what was manually confirmed and how>
```

## Creating vs. editing

```bash
# Create (the title is complete now: it carries no PR number)
gh pr create --title "..." --body "$(cat <<'EOF'
...
EOF
)"

# Reformat the title or body after creation
gh pr edit <N> --title "..." --body "$(cat <<'EOF'
...
EOF
)"
```

Always pass `--body` via a heredoc so multi-line Markdown formatting
survives shell quoting.
