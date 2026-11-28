---
status: placeholder
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, runner, web, workspace]
---

# Phase 3: Shape

This phase is one part of the SDLC framework in [README.md](README.md).
What it reads and writes is in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

## Intent

Turn the investigation into an intent that execute can follow without asking.
The decisions are made here with a person, in rounds, and the agent never answers them.
For a task above `small` the output is an approved spec, and for a `large` one a plan.

## Gate

A person answers the decisions and approves the spec. Mandatory when a spec is written.

## What a team fills

The domains and profiles a spec may name, the decisions a team always wants asked, and the spec's extra sections.

## Design

Placeholder. The design of this phase is to come.
The earlier detailed design is kept in [stage-1-shaping-design.md](../../archive/stage-1-shaping-design.md).

## Open Questions

- Is `plan` its own workflow or a section of `spec.md`?
- Does a `small` task skip the decisions rounds?
