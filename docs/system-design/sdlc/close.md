---
status: placeholder
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, runner, web]
---

# Phase 5: Close

This phase is one part of the SDLC framework in [README.md](README.md).
What it reads and writes is in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

## Intent

Prove the change, put it in front of a person and hand over.
The checks the spec names have run, the branch is rebased and pushed, and a merge request is open with a summary.
The run ends at the merged change, and validation after the merge is outside the factory (`post-factory-validation.md`).

## Gate

A person reviews the merge request and merges it. Mandatory, and the factory never merges.

## What a team fills

What the checks are and how they run, and what a review looks for.

## Design

Placeholder. The design of this phase is to come.

## Open Questions

- Should close open the merge request itself, as `open_mr` does today, or stop at a pushed branch?
- Does a review need its own gate at high `sensitivity`?
