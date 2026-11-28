---
status: placeholder
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, runner, stack]
---

# Phase 4: Execute

This phase is one part of the SDLC framework in [README.md](README.md).
What it reads and writes is in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

## Intent

Make the change the spec describes, in the run's own worktree and Docker stack.
The locks the spec's `needs` name are taken first, and the change is checked as it is built.
Execute never pushes to the main branch and never opens the merge request.

## Gate

None by default. A person is asked only when the agent raises a point it cannot settle. Optional gates by `sensitivity`.

## What a team fills

The implementing agent, its skills and its working rules, such as test first for a `fix`.

## Design

Placeholder. The design of this phase is to come.

A live view of a running session and mid-session questions are recorded as a deferred direction in the earlier design: [stage-1-shaping-design.md](../../archive/stage-1-shaping-design.md).

## Open Questions

- How does an agent raise a point mid-session, and how does the workflow turn it into a gate?
