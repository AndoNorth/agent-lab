---
status: placeholder
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, runner]
---

# Phase 1: Preflight

This phase is one part of the SDLC framework in [README.md](README.md).
What it reads and writes is in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

## Intent

Prove the run can start, and pin what it works on.
The ticket is read, the repo is aligned to latest `main` with the commit pinned, and the credentials, domains and locks the run needs are checked.
Nothing is investigated or changed here.

## Gate

None. A failed check fails the run before any session starts, with a message that names the fix.

## What a team fills

Extra checks, such as a team's own service being up.

## Design

Placeholder. The design of this phase is to come.
The earlier detailed design is kept in [stage-1-shaping-design.md](../../archive/stage-1-shaping-design.md).

## Open Questions

- Does preflight take the locks, or only check they exist, with the lock taken at the start of execute?
- Is the pin recorded in `preflight.json` or in `run.json`, which holds it today?
