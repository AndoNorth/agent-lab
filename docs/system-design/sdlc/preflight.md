---
status: draft
date: 2026-11-26
updated: 2026-11-28
issues: [68, 73]
scope: [workflow, runner]
---

# Phase 1: preflight

This phase is one part of the SDLC framework: the vocabulary, ownership, task attributes and the artifact store are in [README.md](README.md).

## Contract

Inputs and outputs for every phase are in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

Purpose: prove the run can start, and pin what it works on.
The platform requires: the ticket read, the repo aligned to latest `main` with the commit pinned, and the credentials, domains and locks the run needs checked.
Gate: none. A failed check fails the run before any session starts, with a message that names the fix.
Required artifacts: `preflight.json` (the ticket as read, the pinned `base_sha`, the checks and their results).
Team fills: extra checks, such as a team's own service being up.

Today the pin is recorded in `run.json` by the `prepare` step, and `preflight.json` is a proposed artifact that would hold it with the other checks.

## Problem

The plan is also built from a repo digest that the wrapper reads through the code host API, which fails with `404 Project Not Found` for a repo that is already on the lab host as a mirror.

## Goals

- A run on the `shaped` pipeline starts from the repo mirror aligned to latest `main`, pins that commit for the whole run, and never reads the repo through the code host API.

## Architecture / Design

**Prepare.**
`prepare` records the base commit the run works from.
The mirror is kept current by the operator's sync, which holds the GitLab token, so `prepare` does not fetch from GitLab by itself.
`prepare` is a short request to the runner (`POST /prepare`), because the runner already mounts the mirrors read only at `/mirrors`.
The worker passes the limit and records the pin: it writes `run.json` with the commit, and a retry or a later call reads the first pin back and never moves it.
The runner reads the age of the sync from the `.last-sync` stamp in that directory, and the limit is `SFCT_MIRROR_MAX_AGE_H` on the wrapper, 24 hours by default like the workspace preflight.
When the stamp is older than the limit, or the target's mirror is missing, the run fails with the sync instruction, and otherwise `prepare` pins the mirror's `main` SHA in `run.json`.
Every later session clones the target at that SHA, so the investigation, the shaping rounds and the execution stage all see the same code.
Re-aligning to a newer `main` is a closing stage action (rebase), not a stage 1 one.
For a shaped run the repo digest is not read through n8n: the agent reads the checkout itself.

## Open Questions

- Whether `prepare` should also verify that the mirror's `main` is the commit the code host reports, which needs a credential the runner holds only for pushes.

## References

- `python/pipelines.py` (the step registry), `workspace-template/` (pipelines, agents, preflight)
- `docs/system-design/shared-domain-locks.md`: the locks a run may need, and when they are taken
