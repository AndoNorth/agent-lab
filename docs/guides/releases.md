# Release notes

Release notes live in GitHub Releases, one per `vX.Y.Z` tag, and nowhere else in the repo.
There is no committed `CHANGELOG.md`: a second copy of the same facts would need its own commit per release and would drift.
A markdown file for sharing is regenerated from git history whenever one is needed.

## Where the notes come from

Every PR is squash merged, so each change is exactly one commit subject in the form [`git-conventions.md`](../../.claude/rules/git-conventions.md) defines:

```
type(context)!: [#N] message (#PR)
type(context): [no-issue] message (#PR)
```

`python/changelog.py` reads those subjects between two refs and groups them.
The title of a PR is therefore the release note, so write it for a reader who has not seen the diff.

| Part of the subject | Becomes |
| ------------------- | ------- |
| `type` | The section: Features, Fixes, Performance, Refactors, Documentation, Tests, Chores. Anything else, and any subject that is not in the form, goes to Other. |
| `(context)` | A bold prefix on the entry. |
| `!` after the type | A Breaking changes section above every other section. |
| `[#N]` | A link to issue `N`. `[no-issue]` adds nothing. |
| `(#PR)` | A link to the PR. A commit with no PR number links to the commit. |

## Titles are checked

A PR title becomes a release note only if it is in the form, so CI holds it there.
The `PR title` job runs `python/title_check.py title` on every PR, again whenever the title is edited, and lists what is wrong: a type outside the sections above, a missing or unlisted context, a missing `[#N]` or `[no-issue]`, or a PR number the title should not carry, since GitHub appends `(#PR)` when it writes the squash subject; a merge that sends its own commit title must end it with ` (#N)`, or the notes link the commit instead of the PR.
The contexts are the lines of [`.github/title-contexts.txt`](../../.github/title-contexts.txt).
After a push to main the `Main subjects` job lists subjects not in the form; it only reports.
Both run from `python/title_check.py`, which reads the pattern from `python/changelog.py`, so the generator and the check cannot disagree.

## Generate the notes

```sh
python3 python/changelog.py                              # the highest v* tag to HEAD
python3 python/changelog.py --start v0.1.0 --end v0.2.0  # an explicit range
python3 python/changelog.py --output notes.md            # to a file, for sharing as markdown
```

With no tag yet, it lists the whole history.
Links use the `origin` remote, or `--repo-url`.
It needs only git and Python, and `--start` is exclusive, like `git log start..end`.

## Cut a release

Tagging is a person's decision, and an agent does not push tags.

```sh
git tag -a v0.1.0 -m "v0.1.0" origin/main && git push origin v0.1.0
python3 python/changelog.py --end v0.1.0 --output /tmp/notes.md
gh release create v0.1.0 --title v0.1.0 --notes-file /tmp/notes.md
```

Edit the Release on GitHub to add a short summary above the generated list.
The generated part is the audit trail, and the summary is what a reader takes in.

## Sharing the changelog as a file

Run the generator with `--output`, or copy the body of a Release.
Do not commit the result.
