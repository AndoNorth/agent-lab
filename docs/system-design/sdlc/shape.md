---
status: placeholder
date: 2026-11-28
updated: 2026-12-30
issues: []
scope: [workflow, runner, web, workspace]
---

# Phase 3: Shape

This phase is one part of the SDLC framework in [README.md](README.md).
What it reads and writes is in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

## Intent

Turn the investigation into an intent that execute can follow without asking.
The decisions are made here with a person, in rounds.
The shaper rates every decision, the engine asks the person the ones that matter most, and the agent decides the smaller ones and keeps them, with a reason, for review.
The agent never decides a call that reverses an ADR or intent entry, touches credentials or security, or answers what the ticket asks, except in auto mode, where it may accept the spec once its derived confidence reaches a threshold, and otherwise asks a person after a set number of turns.
For a task above `small` the output is an approved spec, and for a `large` one a plan.

## Gate

A person answers the asked decisions, may open the full list and reopen any call, and approves the spec. Approval binds the agent's calls. Mandatory when a spec is written.

## What a team fills

The domains and profiles a spec may name, the decisions a team always wants asked, and the spec's extra sections.

## Design

The interactive speccing session, its `spec.json` contract, decision tiers, templates, diagrams and versions are designed in [speccing-session.md](../speccing-session.md). It is a draft until its epic's pieces are built, and the shape code as built still asks every decision.
The earlier detailed design is kept in [stage-1-shaping-design.md](../../archive/stage-1-shaping-design.md).

## Open Questions

- Is `plan` its own workflow or a section of `spec.md`?
- Does a `small` task skip the decisions rounds? With the engine's floor, a ticket with no must-ask decision and none above the floor asks nothing and goes to approval.
