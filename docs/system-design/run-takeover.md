---
status: draft
date: 2026-11-27
updated: 2026-11-28
issues: [101]
scope: [runner, workflow, web]
---

# Take a run over and hand it back

The direction replaces this design with a live handoff, a new interactive session started from a handoff packet: see [direction.md](direction.md). This page stays as the record of the takeover design.

Issue: #101.
Related: #64 (hc dispatch hardening), #62 (token handle lifecycle), `docs/archive/stage-1-shaping-design.md` (live session state).

## Problem

A dispatched run is a headless `claude -p` process in a per-run worktree on the member's herdr core.
It runs with `--no-session-persistence`, takes its prompt on stdin and streams events to a file, so nobody can type into it.
When a run goes wrong or needs a human, the only options today are to cancel it or wait for the gate.
A developer cannot take the session over, work on it from their own workspace with their own skills and tools, and give it back.
The worktree and `hc` session are deleted when the job ends, so there is nothing left to attach to.
Temporal sees the job only through activity heartbeats and runner polling, and knows nothing about the `hc` session.

## Goals

- A developer can take a running run over from the UI, and the headless agent stops cleanly.
- The developer works interactively on the remote machine, in the run's worktree, with their own skills and tools.
- The developer hands the run back, and the workflow continues from the next step with the branch as it now stands.
- The workflow shows the run as taken over, with who has it, so nothing else touches the worktree meanwhile.
- A taken-over run that is never handed back is cleaned up when its lease ends.

## Non-goals

- Several developers steering one session at once.
- Giving the developer the run's Claude token. The run token stays tied to the run.
- A web terminal. The developer attaches with `hc attach` or ssh.

## Design

**Workflow.**
A `takeover` action, an update like `cancel`, moves the run to a new state `TAKEN_OVER` and records the owner.
A `handback` action moves it on to the next step.
Both are valid only in the states where an agent step is running or has just finished.
The new state and actions sit behind `workflow.patched`, so runs in flight replay safely.

**Runner.**
`takeover` stops the headless process and keeps the worktree and branch.
Cleanup is deferred behind a lease, so a forgotten takeover does not leak a worktree.
A run that may be taken over drops `--no-session-persistence`, so the developer can `claude --resume` the session.

**Developer side.**
The developer attaches to the member's core with `hc attach` or ssh and works in the worktree.
Their skills and tools come from their own workspace, synced into the worktree for the session.
They authenticate as themselves on the machine, not with the run's token handle.

**Handback.**
The workflow reads the branch head and the worktree state, records a step row for the human work, and resumes.
The worktree is then removed as it is for any finished job.

## Validation

- Workflow tests: `takeover` and `handback` are refused in the wrong states, a taken-over run does not advance, and a lease expiry ends the run cleanly.
- Runner tests: takeover keeps the worktree, and the deferred cleanup removes it at lease end.
- A mock stack check that a run is taken over and handed back with the fake harness.
- A lab check that a developer can attach and resume the session.

## Rollout

Takeover is opt-in per target until the lab check passes.

## Open questions

- Can `hc attach` work without an account on the owner's core? The factory spike lists this as unsolved, with a worker-run terminal proxy or a read-only `hc read` mirror as options.
- How long is the lease, and who can extend it?
- Which steps allow a takeover, and does a takeover during the plan step differ from one during implement?
- How do the developer's skills reach the remote worktree without copying secrets?
- Does the human work count against the run's token budget or its time budget?
