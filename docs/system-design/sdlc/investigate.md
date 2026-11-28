---
status: draft
date: 2026-11-26
updated: 2026-11-28
issues: [68, 73]
scope: [workflow, runner, web, workspace]
---

# Phase 2: investigate

This phase is one part of the SDLC framework: the vocabulary, ownership, task attributes and the artifact store are in [README.md](README.md).

## Contract

Inputs and outputs for every phase are in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

Purpose: build enough context to shape, and no more.
It gathers what is known, never chooses a solution, and settles the task's identity.
The platform requires: a read-only session over the pinned checkout, and a person's approval.
Gate: a person approves the investigation or sends it back with feedback, and may change the size. Mandatory.
Required artifacts: `investigation.md` (findings with `file:line` citations, `tag`, `size`, candidate directions, what is unknown).
Team fills: what to look at (a frontend team's investigation reads components and design tokens, a backend team's reads handlers and migrations), and a reproduction workflow for a `fix`.

## Problem

The agent reads the repo in the same call that writes the plan, so a person cannot see or correct what it found before it decides.
Nothing the run learns survives it, and a person who wants to steer a change has no place to see the findings.

## Goals

- An `investigate` session reads the checkout and writes `investigation.md`: findings with file citations, a `tag`, a `size`, candidate directions and what is still unknown.
- A person approves or sends back the investigation at a gate before shaping starts.

## Architecture / Design

**Gate and rework.**
`approve_investigation` approves, or sends feedback that reruns `investigate`, and a person may change `size` before approving.
The feedback and the size override are stored as `feedback.vN.json`, and `investigation.md` is only ever written by a session.
The investigation rework loop has its own cap of three reruns.

**Run page.**
At the investigation gate it renders `investigation.md` (as sanitised markdown, never raw HTML) with the size selector and the approve and feedback actions.

Sessions, artifacts and the gate actions that investigate shares with shape are in [README.md](README.md).

## Open Questions

- Whether the investigation gate and the first decisions round should be one screen when the findings are short.
