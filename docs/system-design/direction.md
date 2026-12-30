---
status: draft
date: 2026-12-30
updated: 2026-12-30
issues: [181, 182, 183, 231]
scope: [direction, vision, web, workspace, metrics, releases]
---

# Direction: a shared factory that improves itself and then builds itself

## Problem

The factory began as a proof of concept: pick one ticket, an agent plans it, asks questions and opens one merge request.
That is still what it does, and the design pages describe it well.
What they do not say is where it is going: one engine that several people share, whose AI workspace the factory improves through its own runs, and whose own repository is eventually built by it.
Without that written down, each design page assumes a different future, and the people building it cannot tell which piece to build next.

## Goals

- Say what the factory is for, in one place that the README and ARCHITECTURE.md link to.
- Name the parts of the direction, so a design page can say which part it serves.
- Name the epics that carry the direction, the four to start now and the five that wait.
- Say which parts of the open alignment report (PR #180) this direction carries and which it leaves.

## Non-Goals

- Designing any part. Each part gets its own design page, filed as one piece of an epic.
- The initial software delivery pipeline for a project. How a ticket becomes a merged change stays as built, and refining it is a later epic.
- Renaming the project. The name is settled below, and a piece of the Releases epic does the rename, not this page.

## Direction

The factory is a shared engine, deployed once for a team, with two sides in one web app and a way to measure itself.

### Operations side

The part people use every day, in the web app: a board of the work, the runs and their steps, the resources the factory is using, and the flow of work between steps.
A person starts runs, answers the agent's questions and approves at gates here, and sees what the others are doing.
Several people can share one engine and act on the same board.
Sign-in comes later (see "Later epics"), so a shared deployment trusts the people who can reach it.

### Self-improvement side

The other part of the web app shows the AI workspace the engine dispatches agents into: its tools, its pipelines and its state.
Runs produce lessons, and the factory turns a lesson into a suggestion for the workspace.
A suggestion is a pull request on the workspace, so a person reviews it like any other change, and nothing changes the workspace by itself.
This is how the factory improves its own AI workspace.

### Metrics

Each run is tagged when it is dispatched, with one run id on the agent session, the process scope, the worktree folder and the model usage the run causes.
With that tag, the factory's share of the machine and of the model allowance can be told apart from other work on the same computer.
The numbers come from what the engine already records: the step rows, `run.json` and the usage ledger.
The metrics design page settles the groups of metrics.

### The workspace: template plus a project layer

The AI workspace is [workspace-template/](../../workspace-template/) plus a project layer.
The template holds what every deployment needs.
The project layer holds what one project adds: its repo cards, domains, pipelines, the tools its agents draw on and the checks that prove a change.
The first project layer is this repo's own, in this repo, so the factory can run its own work and improve its own workspace before it builds itself.
A later epic moves project layers into repositories of their own.
This reverses one call of the alignment report, which wanted the workspace in a repository of its own from the start.

### Versioned releases

The engine gets a version.
Pull request titles follow the repo's commit convention and a check holds them to it, so the changelog generated from them is complete.
A person starts a release, and the engine's version appears where a run is recorded and in the web app.
The release process is the third epic.

### Building itself

Once the engine is stable, the factory takes over building this repo.
That step, the cutover, waits for the epics below to be built, and is one of the later epics.
The standing-role rule stays: the operator is the one standing role, every agent is task-scoped, and no agent starts a run, approves or merges.
See [ARCHITECTURE.md](../../ARCHITECTURE.md#standing-roles-and-task-scoped-agents).

## Epics

Each epic is a GitHub issue from the [epic template](../../.github/ISSUE_TEMPLATE/epic.md), with the `epic` label, a `theme:` label and its pieces as a list, and it is delivered as [epic-delivery.md](../guides/epic-delivery.md) describes.

1. **Direction** (#181, `theme: factory`).
   - Vision: this page, the README purpose, ARCHITECTURE.md, the glossary and the target diagrams.
2. **Factory UX** (#182, `theme: ui`).
   - Metrics design: dispatch tags and the metric groups, from the step rows, `run.json` and the usage ledger.
   - Operations design: the board, the runs, the resources and the flow in the web app.
   - Self-improvement design ([improvement.md](improvement.md)): the workspace's tools, pipelines and state, lessons and suggestions as workspace pull requests. Deferred until the loop and tool metrics are built.
   - Dogfood workspace: this repo's project layer on the workspace template.
3. **Releases** (#183, `theme: factory`).
   - Rename: the project becomes `agent-lab` before the repo is made public and before v0.1.0, so the first release ships under that name.
   - Release titles: a check that holds pull request titles to the convention, squash merges that take the pull request title, and the choice of making the repo public so the check can block a merge, after a scan of its history for secrets and private names.
   - Release workflow: one engine version from tags, the next version from the commit types, a Release button, and the version shown in the web app and in run records.

4. **Interactive speccing** (#231, `theme: factory`).
   - Speccing session design ([speccing-session.md](speccing-session.md)): a spec of diagrams and decisions with tiers, ratings and versions, one `spec.json` contract, and two templates chosen at Start, decision cards and the superpowers spec.
   - Build pieces: the spec contract, files instead of inline replies, decision triage, the two templates, the decisions and spec views, draw.io diagrams, proof on both templates, and spec-only runs.

## Later epics

Each is filed when the captain asks for it.

1. **Delivery pipeline.** Baseline of the base commit, scored validation, a roster and handoff packets between steps, and iteration until exit checks hold.
2. **Live handoff.** Continuing a run in a new interactive Claude session through `hc` with a handoff packet, instead of taking over the headless session. It replaces the takeover design in `run-takeover.md`.
3. **Toolset and workspaces.** Agent clients beyond Claude, a toolset in the workspace that grows per project, and project layers in repositories of their own.
4. **Shared use, then sign-in.** Several people's runs at once with slots, locks and caps, then sign-in, runs dispatched as each person's own host user, credit for who acted, and a limit on who may approve.
5. **Cutover.** The factory builds this repo, rehearsed first on the sandbox repo, and run from a release.

## The alignment report in PR #180

PR #180 is open and is the captain's to merge or close, and this page changes nothing in it.
The report maps two reference kits onto this repo.
This direction takes the report's ideas and no kit code, as the report decides.

| Part of the report | What the direction does with it |
| ------------------ | ------------------------------- |
| The standing role and task-scoped agents | Carried. Already merged in PR #178 and kept as written. |
| Improving the workspace with the factory | Carried, as the self-improvement side and its suggestions as workspace pull requests. |
| Dogfooding the factory on its own repo | Carried, as the dogfood workspace piece and, later, the cutover. |
| Pull request titles and release notes from them | Carried, as the Releases epic. |
| The workspace as a separate repository (call 9) | Changed. The workspace stays in this repo as the template plus a project layer. Project layers move to their own repositories in the toolset and workspaces epic. |
| Baseline, scored validation, roster and handoff packets | Left for the delivery pipeline and live handoff epics. |
| Who a person is, and who may approve | Left for the shared use and sign-in epic. |
| Policy and workspace trust, and the compatibility check | Left for the toolset and workspaces epic. |
| Background work on spare allowance, and a separate scouting factory | Not carried. The calls on these are open and the direction does not decide them. |

## The name

The captain chose `agent-lab`, from the first deployment's name, as the project's name.
The rename is done ahead of making the repo public, as a piece of the Releases epic (#183), so that v0.1.0 ships as `agent-lab`.
The GitHub repository is now `AndoNorth/agent-lab`, renamed from `ai-atm-n8n`; the packages keep their names, and the `SFCT_` settings and `verify-sfct-*` skills keep their prefix.
After the rename a deployment is called a lab.

## References

- [ARCHITECTURE.md](../../ARCHITECTURE.md): the concept, the short-term target and the long-term goal.
- [glossary.md](../glossary.md): the terms used above.
- [releases.md](../guides/releases.md): how release notes are made today.
- [epic-delivery.md](../guides/epic-delivery.md): how an epic is aligned, built and closed.
- [run-takeover.md](run-takeover.md): the takeover design that the live handoff epic replaces.
