---
name: drawio
description: Draw a figure for a spec as draw.io XML in .factory/out/figure-<id>.drawio. Use when a part of the design has a flow, a state or a layout that a diagram shows better than words, and when a person's note asks to redraw a figure.
---

Written for this workspace. It uses no text of draw.io's own `drawio` skill, which is AGPL-3.0 in `github.com/jgraph/drawio-mcp`; read that repository's `shared/xml-essentials.md` for the shapes and styles this page does not cover, when you have network access.

A figure is one file you write, `.factory/out/figure-<id>.drawio`, with `<id>` in lowercase letters, digits and dashes.
You write the source only. The engine exports it to `figure-<id>.drawio.svg` with draw.io's own headless export, so you never run a diagram tool, write an SVG or a PNG, or lay out a Mermaid file.
List the figure in `decisions.json` under `figures` with its `id` and a `title`.

## The file

```xml
<mxfile host="agent-lab">
  <diagram name="Signing flow" id="flow">
    <mxGraphModel dx="800" dy="400" grid="1" gridSize="10" page="1" pageWidth="800" pageHeight="400">
      <root>
        <mxCell id="0"/>
        <mxCell id="1" parent="0"/>
        <mxCell id="sender" value="Sender" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;" vertex="1" parent="1">
          <mxGeometry x="40" y="40" width="120" height="60" as="geometry"/>
        </mxCell>
        <mxCell id="proxy" value="Signing proxy" style="rounded=1;whiteSpace=wrap;html=1;" vertex="1" parent="1">
          <mxGeometry x="240" y="40" width="140" height="60" as="geometry"/>
        </mxCell>
        <mxCell id="e1" style="endArrow=classic;html=1;" edge="1" parent="1" source="sender" target="proxy">
          <mxGeometry relative="1" as="geometry"/>
        </mxCell>
      </root>
    </mxGraphModel>
  </diagram>
</mxfile>
```

## Rules

- Cells `0` and `1` come first and every other cell has `parent="1"` or a container's id. Every id is unique.
- A box is a `vertex="1"` cell with a `mxGeometry` of `x`, `y`, `width` and `height`. A line is an `edge="1"` cell with `source` and `target` ids and a `relative="1"` geometry.
- Keep text short and put at most about fifteen boxes in one figure. A figure over 256 KiB once exported is refused, so split a bigger one in two.
- Leave at least 40 units between boxes, and size a box to its label so no word is cut off or overlaps another.
- Draw one flow, state or layout per figure, and name the figure's title for the question it answers.
- Write plain draw.io XML. A DOCTYPE or an entity is refused.

## Redrawing

The figures of the last version are in `.factory/` as `figure-<id>.drawio`.
Write every figure the spec keeps again into `.factory/out/`: copy the ones nobody asked to change as they are, and change only the figure a person's note names.
When `.factory/answers.json` has `figure_notes`, redraw each figure it names to match the words, and keep it listed.
The engine marks a figure whose source changed, so a reader sees what you redrew.
