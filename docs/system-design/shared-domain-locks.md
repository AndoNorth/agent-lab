---
status: draft
date: 2026-11-26
updated: 2026-11-26
issues: [93]
scope: [wrapper, workflow, workspace, runner]
---

# Shared domain locks and cached domain state

## Problem

Several agents can be dispatched at once, and they share things that only one of them can use at a time.
One agent brings a docker stack up, a second brings the same stack up on the same ports, and both runs fail in ways that look like code bugs.
The same holds for the shared kind cluster, a port range, and a dev database.
Today the only protection is a lab-wide dispatch lock (one worker at a time, `rollout.md` step 2 in the lab docs), which also rules out every run that could safely overlap.
A running stack is also expensive to start, and an agent that finds one up has no way to know whose it is, whether it is healthy, or whether it may reuse it.

## Goals

- A run can ask for a named domain lock, and is told it has it, must wait, or cannot have it, with the current holder named.
- A lock has a type, declared in a reviewed file, that says whether it is exclusive or shared and how long a lease lasts.
- A lock is always released: when the run ends in any state, when its lease runs out without a heartbeat, and when an operator frees it.
- Agents on the same machine can read and write a small piece of state per lock (for example "stack up, ports, healthy at"), so a second agent reuses a running stack instead of starting another.
- The run page shows a run waiting on a lock, who holds it, and for how long.
- With no locks declared, a run behaves exactly as today.

## Non-Goals

- A general distributed lock service, or locks across machines.
- Locking git branches, files in a worktree, or tracker tickets, which already have their own rules.
- Preventing a malicious agent from ignoring the lock on a resource it can reach directly.
  The lock is a coordination rule between cooperating agents, not a sandbox.
- Starting, stopping or health-checking the resource itself.
  The lock records facts that the holder reports.

## Architecture / Design

**One authority.**
The wrapper (`python/ticket_agent`) owns the registry in a SQLite file on its volume, the same pattern as the inference gateway ledger (`python/inference_gateway/ledger.py`).
Agents and workflows go through the wrapper's API, never the file, so there is one writer and no file locking between processes.

**Lock types as data.**
A `locks.yaml` beside `targets.yaml` is edited through a reviewed merge request.
Each entry has an `id`, a `mode` (`exclusive` or `shared` with `max_holders`), a `lease_s`, and an optional `state_keys` list that names what a holder may record.
Example ids are `docker-stack`, `kind-cluster` and `dev-ports`.
A request for an id that is not in the file is refused, as an unknown target is today.

**Tables.**
`locks(id, holder_run_id, mode, acquired_at, heartbeat_at, lease_s)` holds one row per holder, so a shared lock has several.
`lock_state(id, key, value, set_by_run_id, set_at)` holds the cached facts.
`lock_waiters(id, run_id, since)` orders the queue, first come first served, so a long holder cannot starve a waiter.

**Two ways to take a lock.**

1. The pipeline declares it.
   A step in the pipeline (#73) lists `needs: [docker-stack]`, and the workflow acquires before that step and releases when the run ends.
   The agent does nothing and cannot forget.
   A run that cannot get the lock enters a new `WAITING_FOR_LOCK` state, shown on the run page, and Temporal's own timer polls for the lock with a bounded wait, then fails the step with the holder named.
2. The agent asks.
   A `domain-lock` command in the AI workspace (`workspace-template`, with a skill that says when to use it) calls the wrapper with the run's own scoped credential: `acquire <id> [--wait <s>]`, `state get|set <id> <key> [value]`, `heartbeat <id>` and `release <id>`.
   This covers a lock an agent only discovers it needs midway, such as "I found I must start the stack".

Both write the same rows, so a lock taken by a pipeline step is visible to an agent and the other way round.

**Credentials.**
The command authenticates with a handle scoped to one run and to the lock calls only, never the integration key.
It follows the token handle work in #61 to #63, and the lock API is refused to a handle that is not for the run named in the request.
A run can only release or write state for a lock it holds.

**Release.**
The workflow releases every lock of the run in a `finally` step, whatever state the run ended in, including cancel.
A lease that has no heartbeat for `lease_s` is reclaimed by the next acquire, which covers a killed worker.
An operator frees a lock from the System page, and the freed holder's next heartbeat fails with a clear message.

**State semantics.**
State is advice from the last holder, not truth.
Every read returns `set_by_run_id` and `set_at`, and the guidance for agents is to verify (for example `docker compose ps`) before reusing.
State of an exclusive lock survives release until it expires, so the next holder can reuse the stack that was left up, and is cleared early when an operator marks the resource gone.

**Ephemeral by design.**
Every state row carries `expires_at`, taken from a `ttl_s` on its state key in `locks.yaml` (one hour by default), and an expired row is ignored on read and deleted on the next write.
Nothing in the registry is history: a run's own record is its artifact directory (see `sdlc/README.md`), and the registry holds only what is true enough to act on now.
The file is SQLite in WAL mode with the wrapper as the only writer, so there is no daemon, no replication and no file locking between processes.

**Domain state without a lock.**
Some facts belong to a domain and not to a lock, for example "migration 0042 applied to the dev database".
`domain_state(domain, key, value, set_by_run_id, set_by_job_id, set_at, expires_at)` holds them under the same rules: advice, with provenance, expiring.
`lock_state` is the same table with the lock id as the domain, so one table serves both.
Every row names the run and the job that wrote it, so an agent or a person can open that session's trace to see why the fact was recorded.

**One agent at a time for now.**
The lab dispatches a single run at once, so a lock is never contended yet.
The order of delivery follows that: the state table, the in-flight snapshot and the spec checks below are useful with one agent, and contended acquire, queueing and `WAITING_FOR_LOCK` come when a second concurrent run is allowed.
The acquire path is still built and tested with two simulated runs, so lifting the single run limit is a configuration change.

**Integration with the shaped pipeline.**
The approved spec decides which locks a run needs: its `factory.needs` and `factory.domains` are checked against `locks.yaml` when the spec is approved, a name that is not a declared lock type is refused, and the execution stage acquires them before it brings anything up.
So the pipeline author does not hand write `needs:` per step for a shaped run.
Before each `investigate` or `shape` job the engine stages a read-only `context/in-flight.json` into the sandbox: the other runs in flight, the domains their drafts or approved specs name, the locks held and the unexpired domain state.
Sessions never call the wrapper, because they run headless and have no scoped credential yet (#61 to #63).
When the domains of a spec overlap another run in flight, the spec gate shows a warning that names the other run, and approval is never blocked by it.

**Order with the budget and the rate cap.**
A run waiting on a lock spends no tokens and holds no run slot beyond the existing one.
The wait counts toward neither the agent time nor the waiting-on-a-person time on the run page, and is shown as its own line.

## Validation

- Registry unit tests on an in-memory SQLite: exclusive and shared modes, FIFO order of waiters, release by the holder only, lease expiry reclaimed by the next acquire, state kept across release.
- Loader tests for `locks.yaml`: unknown mode, duplicate ids, a pipeline step naming an id that does not exist, all refused at load.
- API tests: a handle for another run is refused, an unknown id is a 404, and the holder is named in a busy answer.
- Workflow tests with the Temporal test environment: a run waits, then proceeds when the holder finishes, a cancelled run releases, and a failed run releases and a restart acquires again.
- A mock stack check with two runs on the same exclusive lock: the second shows `WAITING_FOR_LOCK` with the first named, then runs.
- Web tests for the waiting state and holder line.

## References

- `python/inference_gateway/ledger.py`: the SQLite on a volume pattern.
- `docs/system-design/sdlc/README.md` and `sdlc/shape.md`: the artifact store, the `factory` block of the spec and the in-flight snapshot.
- [Zed's DeltaDB](https://zed.dev/blog/introducing-deltadb): fine grained operations with stable identities, linked to the agent conversation that produced them.
  Adopted: provenance on every row (run id, job id, time) and reading prior state with its source.
  Not adopted: CRDT style operation logs and sync.
  They exist so many writers can edit one text buffer without conflicts, and here there is one writer, a few small facts and one machine, so last write wins with provenance is enough.
- `python/targets.yaml` and `docs/system-design/targets.md`: the reviewed file pattern.
- `python/ticket_agent/secrets.py` and `docs/system-design/per-run-token.md`: handles, and issues #61 to #63 for scoping them.
- #73 pipelines as data, and #68 the factory components epic.
- The ozzy2 operator repo (`cs-agent-lab-support`): `docs/rollout.md` step 2, the dispatch lock this generalises, and `docs/vision.md`.

## Open Questions

- With one agent at a time, should the first slice be only the state table, the in-flight snapshot and the spec checks, with the acquire path after them?
- Should the pipeline-declared lock (no agent command) come before the agent command, since it needs no credential work and removes the most common clash?
- Is a lease taken from `lease_s` of the type, or does the holder choose up to a maximum?
- Should state of an exclusive lock survive release, as proposed, or be cleared unless the next holder confirms the stack is still theirs to use?
- Where does the operator free a lock: the System page, or only a script, until the web has any operator controls?

## Out of Scope

- Locking across more than one lab host.
- Priorities or preemption: a higher priority run taking a lock from a lower one.
- Metrics and a history of lock use, beyond what the run page shows.

## Rollout / Migration

Ship with an empty `locks.yaml`, so nothing changes until a lock is declared.
The `WAITING_FOR_LOCK` state is added to the run view as a new enum member, so the web must handle an unknown state before the worker can emit it.
The lab-wide singleton in `rollout.md` step 2 stays until a `lab` lock type exists and the stack and cluster are each behind one, and is then replaced by it.
