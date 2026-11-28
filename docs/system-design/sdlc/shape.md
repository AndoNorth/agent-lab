---
status: draft
date: 2026-11-26
updated: 2026-11-28
issues: [68, 73]
scope: [workflow, runner, web, workspace]
---

# Phase 3: shape

This phase is one part of the SDLC framework: the vocabulary, ownership, task attributes and the artifact store are in [README.md](README.md).

## Contract

Inputs and outputs for every phase are in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

Purpose: turn the investigation into an intent that execute can follow without asking.
The decisions are made here, and the agent never answers them.
The platform requires: decisions answered by a person in rounds, and for `size` above `small` an approved spec.
Gate: a person answers decisions and approves the spec. Mandatory when a spec is written.
Required artifacts: `decisions.json`, `answers.vN.json` (engine), `spec.md` with its `factory` block (domains, profile, needs, validation strategy), and `plan.md` when a plan is written.
Team fills: the domains and profiles the spec may name, the decisions a team always wants asked, and the spec's extra sections.
A `small` task with no ambiguity may skip the spec and plan, and still states its intent in `spec.md` in a few lines.

## Problem

A run today goes from a ticket to a plan in one model call, and the person only sees a finished plan to approve or reject.
Nothing is asked until the model decides it is stuck, and the model's questions are free text with a round cap.
A person who wants to steer a backend change has no place to see what the agent found, weigh the key decisions with their trade-offs, and approve a spec that says what the next stage needs.

## Goals

- A `shape` session writes `decisions.json` (at most ten open decisions, each with options, trade-offs and a recommendation) and a draft `spec.md` that follows the recommendations.
- The run page shows the open decisions as cards beside a live preview of the draft spec, and a person answers some or all of them and submits a round.
- Rounds repeat until no decision is open or the person approves the spec early, up to a round cap.
- An approved `spec.md` names the domains, the stack profile and the hot reload choice that the execution stage will use, in a block the workflow can read.
- The spec gate warns, and never blocks, when the spec's domains overlap another run in flight.

## Non-Goals

- Automatic gates or confidence based approval. Every gate is a person for now, and a later setting may relax it (#67).
- Taking a run over into a developer's own session (#101).
- Wayfinder style multi-session maps on an issue tracker.
- An interactive HTML review server. Only a self-contained HTML artifact is reserved, see "Visual slot".
- Writing intent files or ADRs into the workspace without review.
- Splitting the AI workspace from the factory engine onto separate machines.

## Architecture / Design

**Spec `factory` block.**
The `factory` block of `spec.md` holds `domains` (for example `backend`, `db-migrations`, `ui`), `profile` (`backend`, `full-stack` or `docs`), `hot_reload`, `needs` (`docker-stack`, `test-runner`), `sensitivity` and `validation` (the strategy, not a test plan).
The allowed values come from `domains.yaml` in the AI workspace, so each deployment names its own domains, and the engine refuses a spec with a value that is not listed.
The `needs` values are checked against the lock types in `locks.yaml` (`shared-domain-locks.md`), and the execution stage takes those locks before it brings anything up.
The spec gate payload lists the other runs in flight whose domains overlap, and the page shows them as a warning above the approve action.

**Decisions, rounds and spec gate.**
`answer_decisions` carries one entry per decision answered: an option id, or free text, and a decision left unanswered keeps the agent's recommendation as a proposal, not an answer.
After a round the `shape` session reads `decisions.json` with the answers, folds them into `spec.md`, closes the answered decisions into `decided`, and may graduate fog entries into new open decisions.
The round cap is a workflow constant like the existing question rounds.
At the spec gate `request_changes` sends free text as `feedback.vN.json` and reruns `shape`, which revises `spec.md` without opening new decisions.
Decisions rounds and spec revisions each have their own cap of three.
When a cap is reached the person can approve the spec or cancel the run.

**Run page.**
At the decisions gate the left column holds the decision cards, each with its title, why it matters, the options as radios with their trade-offs, a recommended badge and a free text box, and the right column holds the draft spec preview with the sections changed since the last round marked.
Below a narrow breakpoint the columns stack, preview last.

**Visual slot.**
A decision may carry `visual: {artifact: "visual-<id>.html"}`.
The shape reply carries the file as an extra `=== visual-<id>.html ===` section after the spec, and the engine refuses a reply where the decisions and the sections do not name the same files.
The run page renders it in an `iframe` with an empty `sandbox` (no `allow-scripts`, no same origin) and a `<meta>` CSP of `default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:` at the top of `srcdoc`, so the file must be self-contained with inline styles and inline SVG.
The content is fetched through the normal artifact route and never navigated to, so no new route or origin is exposed.

Sessions, artifacts and the gate actions that shape shares with investigate are in [README.md](README.md).

## Open Questions

- Should a person be able to edit `spec.md` directly in the run page before approving, as a new version with the person as its writer? Version one only has the free text `request_changes`.
- Does a `small` ticket skip the shaping rounds and go from the investigation gate straight to a short spec, or does every ticket get at least one decisions round?
- Who owns the domain vocabulary in `domains.yaml`, and does a target restrict which domains a spec may name?
- The first versions of the vendored skills: `grill-with-docs` and `to-spec` have not been read against this design yet, so how much needs adapting is unknown.
- Whether the investigation gate and the first decisions round should be one screen when the findings are short.

## Out of Scope

- Automatic gates, and a per-step model or effort.
- Rendering agent drawn visuals.
