# Epic delivery

How a body of work larger than one pull request is scoped, aligned, built and closed.
It is adapted from the delivery method of AndoNorth/disyard, and it applies to the epics of the direction in [direction.md](../system-design/direction.md).
It is the working style for developing the factory itself, for now, and it is not part of `workspace-template/` or the AI workspace the factory dispatches.

## Artifacts, one source of truth each

| Thing | Lives in | Form |
| ----- | -------- | ---- |
| What an epic must deliver | The epic issue, labelled `epic` and one `theme:` | GitHub issue from the epic template |
| How to deliver it | `docs/system-design/` design page of each piece, reviewed as a pull request | Repo file |
| A unit of work | One issue per piece, filed once that piece's design page is approved, linked from the epic's Pieces list | GitHub issue from the feature or fix template |
| Why the system has this shape | [ARCHITECTURE.md](../../ARCHITECTURE.md) and `docs/diagrams/` | Repo files |

A fact lives in one of these, and the others link to it.

## The steps

1. **Prepare.** The author reads the epic and the pages it touches, then writes the design page of one piece. Questions for the person who decides come first on the page, at most five, each with a recommendation and a default.
2. **Align.** The person who decides reviews the design pull request once. Approval is the alignment, so no separate meeting is held.
3. **File.** Once that design page is approved, its piece becomes an issue, with acceptance criteria that name a command or page and an observable result. A criterion that cannot run yet names the work it waits for.
4. **Build.** One pull request per piece, with a title that follows the repo's commit convention. Pieces in different areas run in parallel, and a piece that changes a shared file says so in its issue.
5. **Verify.** The pull request body follows the `pr-format` skill, and every Test plan line names the exact command run with its captured output. Evidence is output that was captured, never a description of it, and a visible change carries a picture.
6. **Close.** The epic closes when every piece is closed with its evidence linked, the architecture page and diagram are refined with what was learned, and a closing comment says what was built, what moved and what was deferred to which epic.

## Definition of done for an epic

1. Every piece issue is closed with its acceptance criteria ticked and evidence linked.
2. CI is green on `main`.
3. The pages the epic made stale are updated, and `scripts/export-diagrams.sh --check` is clean when a diagram changed.
4. The epic has a closing comment.

## Revisiting a closed epic

A closed epic stays closed and its text is not rewritten.
A gap found later becomes a new issue labelled `revisit`, which links the work that found it and names the check it touches.
