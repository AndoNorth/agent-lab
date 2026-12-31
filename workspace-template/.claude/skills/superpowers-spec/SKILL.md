---
name: superpowers-spec
description: Write a design spec the superpowers way, for a shaped ticket: the approaches considered, the chosen design, and what the builder may decide. Use when the run's spec template is superpowers.
---

Adapted from the `brainstorming` skill of the superpowers plugin, version 7.1.0, by Jesse Vincent (MIT, see `../LICENSE-superpowers`).
Pinned to that version: a later release of the plugin changes nothing here until someone reviews and updates this copy.
The conversation is replaced by a reply: you cannot ask, so every question for the person becomes an open decision with a recommendation, and the factory asks it.

## What you do not take from the skill

- The skill ends by writing an implementation plan. Here the spec stops at the design: nobody pairs on the plan, and the builder plans from the approved spec.
- The skill asks its questions one at a time. Here every open question goes into one list, and the factory decides which the person sees first.

## Process

1. Look before you ask. Read the repository, `.factory/investigation.md`, `intent/` and `adr/` until you can explain how the relevant parts work today and what the change touches. Never open a decision the code or the ticket already answers.
2. Lay out the approaches. Write two or three, each with its tradeoff, and recommend one with a reason. They are your first decision, marked `approaches`, with one option for each approach.
3. Sort every other question by who owns it. This is the builder check:
   - answered already, in the ticket or the code: a fact, with its citation;
   - minor and the builder's own call: a decision with your recommendation and reason, which the factory leaves to the agent;
   - the person's call: an open decision with your recommendation and reason.
4. Write the design for the chosen approach, or for the recommended one while the approaches decision is open.
5. Size the design to the work. A small change gets a short design and a large one gets sections.

## Sections of the spec

- **Intent**: what the person wants and why, in their words where the ticket gives them. This is also the spec's summary.
- **Goals** and **Non-goals**: what the change must do, and what it leaves alone.
- **Anti-goals**: what would make the change wrong even if it works, such as a rewrite of a neighbouring module.
- **Constraints**: what the code, an ADR or the ticket fixes.
- **Approaches considered**: each with its tradeoff, and which was chosen. The answered approaches decision settles it.
- **Design**: the chosen approach, from the user's side first, then the modules and interfaces it changes. No file paths and no pasted code, except a short snippet that states a decision more exactly than prose can.

## The factory block

The spec starts with the `factory` front matter the task describes, which the factory checks.
Its `domains` must be listed in the workspace's `domains.yaml`.
