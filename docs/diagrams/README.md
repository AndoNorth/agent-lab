# Diagrams

Architecture diagrams live in `docs/diagrams/` as draw.io files.
Every `NN-name.drawio` has a same-named `NN-name.drawio.svg` beside it.
Keep both: commit them together.

## Which file is which

- `NN-name.drawio` is the editable source.
  `/drawio` and Claude edit this file.
- `NN-name.drawio.svg` is an export for embedding.
  It carries the diagram XML, so draw.io can still open and edit it.
  Never hand-edit it: regenerate it.

## Regenerating

After changing any `.drawio`, run:

```sh
scripts/export-diagrams.sh
```

This needs Docker.
It runs the headless draw.io export for each diagram in `docs/diagrams/` whose SVG is stale or missing, and `--all` exports every one.
`--theme light` pins the authored palette, so GitHub dark mode does not flip the colours.
The diagrams draw their own dark background for the same reason.

Each export carries a line naming the git blob id of the source it was drawn from, so the check reads content, not file times.
It works in a fresh clone and at any commit, and needs no Docker:

```sh
scripts/export-diagrams.sh --check        # the working tree
scripts/export-diagrams.sh --check HEAD   # a commit
```

It fails when an SVG is stale or missing, when an SVG has no source left, or when a markdown file embeds a `.drawio.svg` that does not exist.
The last two catch a renamed or deleted diagram whose embeds still point at the old name: delete the old SVG and update each embed it names.
The export runs the same check when it finishes.

`.gitattributes` tags `docs/diagrams/` and the export script `verify=diagrams`, so a branch that changes them has the check run on its commit by the push hook (`scripts/verify-owed.sh`), which stops the push until the exports are committed.

## Embedding

In a markdown file in this repo, use a relative path:

```md
![System context](01-system-context.drawio.svg)
```

In a GitHub issue, use the full raw link to the file on `main`.

## Mermaid

Mermaid in the text is fine for trivial flows.
Anything with layout or styling worth keeping belongs in draw.io.
