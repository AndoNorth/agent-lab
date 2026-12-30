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

## One engine version

The whole repo has one version, a SemVer `vX.Y.Z` tag, and no file holds it: a release commits nothing.
`python/engine_version.py` reads it from `git describe` at build time, so the wrapper and worker images, the web build and every run record report the same string:

| Where | Reads it |
| ----- | -------- |
| The wrapper | `GET /config` and `GET /healthz` return `engine_version`. |
| The web app | The header shows it, fixed when `vite` builds (`web/vite.config.ts` runs `engine_version.py`). |
| Each run | `run.json` stores the `engine_version` that ran it, at `prepare` and again at the end of the run. |
| Images | `scripts/stack.sh` exports `SFCT_ENGINE_VERSION` and compose passes it as a build argument, because an image has no `.git`. A value already set wins. |

On a tag the string is `0.1.0`; after it, `0.1.0+3.g1a2b3c4` (three commits on, SemVer build metadata); before any tag, `0.0.0+g1a2b3c4`.
A later workspace manifest can name the engine versions it supports against this string.

## The next version

`python3 python/changelog.py --next-version` reads the subjects since the last `v*` tag and prints the version they call for.
The highest change wins:

| Subject | Raises |
| ------- | ------ |
| `!` after the type | Major, or minor while the major version is 0 |
| `feat` | Minor |
| `fix`, `perf` | Patch |
| `docs`, `refactor`, `test`, `chore`, anything not in the form | Nothing on its own |

With no release-worthy subject it prints nothing and exits 3.
With no tag yet the base is 0.0.0, so the first `feat` gives `v0.1.0`.
This is why the title check matters: a title in the wrong type releases the wrong version.

## Cut a release

Tagging is a person's decision, and an agent never starts the release.
On GitHub, open Actions, choose Release and press Run workflow on `main`.
Tick `dry_run` first to see what it would do.

The workflow (`.github/workflows/release.yml`, which runs `scripts/release.sh`) works on main's head only:

1. Computes the version with `--next-version`, and stops cleanly when nothing is release-worthy.
2. Generates the notes for the range since the last tag.
3. Runs `gh release create vX.Y.Z --target <head>`, which creates the tag and publishes the Release.

A dry run does steps 1 and 2 and prints them, creating no tag and no Release.
`scripts/release.sh --dry-run` does the same in a local clone with all tags.

Edit the Release on GitHub afterwards to add a short summary above the generated list.
The generated part is the audit trail, and the summary is what a reader takes in.
The first tag, `v0.1.0`, is cut only on the maintainer's word.

## Sharing the changelog as a file

Run the generator with `--output`, or copy the body of a Release.
Do not commit the result.
