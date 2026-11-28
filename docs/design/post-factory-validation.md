---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [architecture, workflow, platform]
---

# Post-factory validation

This document records intent and direction only.
Nothing here is built, and the details are left to grow as the requirement does.

## Problem

Validating a change against a running environment is a different job from producing the change.
If the factory owns a shared dev environment, a lock for it and a way to put a branch under test, its runs wait on that environment and its design grows into a deployment pipeline.
The platform already has environments and rollout pipelines of its own, and they are outside the factory.

## Goals

- The factory's job ends at a merged change.
- Validation happens in the platform's own dev, test and prod environments, through the platform's own pipelines.
- Agents observe those environments from outside the factory, with read access to their status.
- We roll forward as much as possible: a failed rollout becomes a new ticket and a new run, not a rollback gate.

## Non-Goals

- Running or owning the rollout pipelines.
- A factory-owned shared dev environment, a lock for it, or a mechanism to put a branch under test.
- Rollback orchestration.

## Architecture / Design

The direction is a boundary.
Inside the factory: a run produces a branch, opens a merge request, and ends when the change is merged.
Outside it: the platform rolls the merged change through its environments and reports the result.
A person or an agent watches that result, and a failure is filed as a new ticket that the factory picks up like any other.
What stays inside the factory are the resources that belong to a run, such as its Docker stack slot and the ports it exposes.

The short-term target still shows a shared dev environment kept stable by a platform operator or agent.
That is the coupled version, and this document is the direction away from it.

## Open Questions

- What may the factory read from dev, test and prod, and through what interface?
- Who owns each rollout pipeline, and who is told when one fails?
- Who keeps the shared dev environment stable while it exists, and is that a role of the platform and not of the factory?

## References

- `docs/design/system-architecture.md`: the short-term and long-term targets this boundary applies to.
- `docs/design/shared-domain-locks.md`: the locks that stay inside the factory.
