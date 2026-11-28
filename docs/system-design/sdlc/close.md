---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, runner, web]
---

# Phase 5: close

This phase is one part of the SDLC framework: the vocabulary, ownership, task attributes and the artifact store are in [README.md](README.md).

Not designed beyond the contract below.
The validation pipeline, the test runner, rebase and push and the hand back come next as their own design.

## Contract

Inputs and outputs for every phase are in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

Purpose: prove the change, put it in front of a person and hand over.
The platform requires: the checks the spec's validation strategy names have run, the branch is rebased and pushed, a merge request is open with a summary, and a person reviews it.
Gate: a person reviews the merge request and merges it. Mandatory, and the factory never merges.
Required artifacts: `validation.md` (the test plan if any, and the results), `summary.md` (intent, validation, risk; it becomes the merge request description) and `run.json`. `review.md` when a review ran.
Team fills: what the checks are and how they run, and what a review looks for.
The run ends at the merged change.
Validation against a running environment after the merge is outside the factory (`post-factory-validation.md`), and a failure there becomes a new ticket and a new run.

## Open Questions

- Should close open the merge request itself, as `open_mr` does today, or stop at a pushed branch?
- Does a review need its own gate at high `sensitivity`, or is the merge request review that gate?

## Out of Scope

- The validation pipeline, the test runner, rebase and push, and the hand back, which are this phase's own design.
