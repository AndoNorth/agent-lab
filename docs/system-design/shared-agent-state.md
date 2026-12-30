---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [architecture, runner, workflow]
---

# Shared agent state

This document records intent and direction only.
Nothing here is built, and the details are left to grow as the requirement does.

## Problem

A run's record is visible to everyone, but the state of the agent that did the work is not.
The session transcript and the worktree live on the host that ran the job and are removed when the job ends.
A second person, or a second machine, cannot see what the agent did, resume its session, or pick up where it stopped.
Takeover and handback, a retried run, and a run that moves between worker VMs all need some of this state to outlive the job.
This follows the rule in `ARCHITECTURE.md` ("Standing roles and task-scoped agents"): an agent keeps nothing between runs, so what must last is shared state, not a resident agent.

## Goals

- Say which agent state is shared, which stays local to the execution plane, and who may read or change each kind.
- Let a person or another agent resume work from a run's shared state without access to the host that ran it.
- Keep the amount of shared state as small as the need, and grow it only when a requirement asks.

## Non-Goals

- Several people steering one session at the same time.
- Sharing credentials: the run token and any person's own token stay tied to who owns them.
- A storage design, a format or a retention policy.

## Architecture / Design

The direction is a split of ownership.
The control plane owns what people need to see: the run record, its steps, gates, usage and artifacts.
The execution plane owns what only the running agent needs: the session and the worktree.
A handoff copies or leases the second kind on demand, for example for takeover, and the lease ends it.

| State | Lives in | Shared today |
| ----- | -------- | ------------ |
| Run record | Control plane, durable | Yes |
| Workspace config | The workspace repo, read by both planes | Yes, read only |
| Session transcript and worktree | Execution plane, removed when the job ends | No |

A sandbox per run keeps the same split, with the sandbox as the thing that is leased or snapshotted.

## Open Questions

- Is the run record enough, or must a second person be able to resume a session?
- What is the smallest piece of session state worth keeping beyond a job?
- Where does shared state live when execution moves to several worker VMs?

## References

- `docs/system-design/run-takeover.md`: the first requirement that needs session state to outlive the job.
- `docs/system-design/shared-domain-locks.md`: small per-lock state that agents on one host can read and write.
- `ARCHITECTURE.md`: the planes this split rests on.
