# Spec template: superpowers spec

The formal one. It follows the superpowers brainstorming skill's design doc, adapted as the `superpowers-spec` skill (MIT, version 7.1.0, see `../.claude/skills/LICENSE-superpowers`).
It covers the spec only. Nobody pairs on the plan breakdown: `implement` plans from the approved spec.

## What the spec holds

Intent, goals, non-goals, anti-goals, constraints, the approaches considered, and the chosen design.
The approaches are the first decision a person is asked, and always asked.

## How it maps to `spec.json`

| Template part | Field |
| ------------- | ----- |
| intent | `summary` |
| goals, non-goals, anti-goals, constraints | `requirements` |
| the approaches considered | the decision marked `approaches`, with one option for each approach |
| the chosen design | `decisions` and `figures`, and the body of `spec.md` |

## The builder check

The skill sorts what the builder may decide from what is the person's call. It maps onto the decision tiers:

| Builder check | Tier |
| ------------- | ---- |
| answered already, in the ticket or the code | `fact`, with its citation |
| minor, the builder's own call | `agent` |
| theirs, the person's call | `ask` |

The engine sets the tier from the ratings and the must-ask marks, as it does for every template, so the session recommends and never chooses who is asked.
