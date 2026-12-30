---
status: draft
date: 2026-11-28
updated: 2026-12-30
issues: []
scope: [architecture, deployment, runner, workflow, direction]
---

# System architecture: a shared factory, its planes, deployment and the path to many VMs

## Problem

The factory began as a proof of concept that took one ticket to one merge request.
The direction now is agent-lab, a shared, multiplayer engine: people use one engine together, the factory improves its own AI workspace, and then it builds itself.
This page is the concept that direction rests on, and [docs/system-design/direction.md](docs/system-design/direction.md) names its parts and epics.

The factory has a system context diagram, and many design docs for single parts, but no one page says how the whole system is meant to be deployed and why.
Three assumptions are held by the people building it and are written nowhere:
the factory and the AI workspace live together on one machine, agents run on that machine without a sandbox, and a change reaches a dev environment only after it is merged.
Without them in one place, each design doc re-derives them, and a decision such as "do we need a sandbox?" or "where does Tilt belong?" gets made again in every thread.
Typical cloud agent platforms make different choices, and we need to say where we diverge, why, and what we would build if resources allowed.

## Goals

- State the concept: a shared engine with an operations side and a self-improvement side in one web app, metrics that tell the factory's share of a machine from the rest, an AI workspace that is the template plus a project layer, and versioned releases.
- State the short-term target: one VM that holds one factory shared by several people, the AI workspace dispatched into it and the provisioned repo checkouts, with agents running in per-run worktrees and no sandbox, and the factory dogfooding on its own repo.
- State the long-term goal: a factory that builds itself, on one central control plane that dispatches runs to a pool of worker VMs, each running ephemeral sandboxes.
- Name the seam between the two, so the long-term goal is a change of harness and not a rewrite of the workflow.
- Say, for each place we differ from a typical cloud agent platform, what we give up and why we accept it.
- Say who is standing and who is not: the human operator is the one standing role, and every agent lives for one task or run.
- Settle the concepts (planes, locks, takeover, shared state, validation) without describing any pipeline in detail.

## Non-Goals

- The steps, gates and state machine of a run, which are framed in `docs/system-design/sdlc/` and described per phase there.
- The contents of a pipeline, an agent definition or a workspace, which `platform-provisioning.md` covers.
- A sandbox implementation, a scheduler, or a choice of VM technology for the long-term goal.
- Security hardening beyond naming what the short-term target gives up.

## Architecture / Design

### The concept: a shared factory that improves itself

The factory is one engine that a team deploys once and shares.
Its web app has two sides.
The **operations side** is a board of work, the runs, the resources they use and the flow between steps, where people start runs, answer and approve together.
The **self-improvement side** shows the AI workspace the engine dispatches into, its tools, pipelines and state, and turns the lessons of runs into suggestions that arrive as pull requests on the workspace, so a person reviews each change to it.

Metrics make the factory measurable.
Each run will be tagged at dispatch with its run id on the agent session, the process scope, the worktree folder and the model usage, so the factory's share of the machine and of the model allowance can be read apart from other work on the same computer.

The AI workspace is [workspace-template/](workspace-template/) plus a project layer.
The template is generic, and a project layer holds one project's repo cards, domains, pipelines, tools and checks.
The first project layer is this repo's own, [workspaces/agent-lab/](workspaces/agent-lab/README.md), which lets the factory run its own work, and `scripts/build-workspace.sh` builds a deployed copy from the two.

The engine is versioned from its git tags, with release notes made from pull request titles and a Release workflow that a person starts: [docs/guides/releases.md](docs/guides/releases.md).
The parts become epics, which [docs/system-design/direction.md](docs/system-design/direction.md) lists.
None of the parts above is built yet unless this page says so.
The standing-role rule below holds throughout.

### Two planes

The **control plane** decides, remembers and gates: the web app, n8n, the wrapper, the Temporal workflow and worker, and the agent runner.
It holds the durable state of a run and turns every question, approval and failure into a gate that a person answers.
The **execution plane** is where an agent edits files and runs commands.
The two planes talk both ways.
The control plane starts and stops runs and delivers answers.
The execution plane reports progress and raises the points where a person is needed.

Today a model-backed step ends by returning questions, the workflow puts them to a person at a gate, and the step is called again with the answers.
The target is that the agent SDK raises the same points inside a running session, and the workflow turns each one into a gate, so a question does not cost a restarted step.
In that target the workflow and the workspace's pipeline configuration own the steps, and the agent only raises the points where it needs a person.
The contract for such a point (what is sent up, what the workflow does with it, what comes back) is the one concept to settle before the low-level state machines, and it is an open question below.

### Standing roles and task-scoped agents

The factory has one standing role, the human operator: the person or people who run a platform, start runs, answer decisions, approve at gates and merge.
Every agent is task-scoped.
A worker, a scout or a manager agent starts for one run, or one step of a run, with everything it knows given to it as inputs: the ticket, the approved spec, the handoff packet from the previous step and named artifacts.
It writes its outputs as artifacts and ends, and it keeps nothing between runs.
What has to last is the run record, a ticket in the tracker or a file in the AI workspace, where a person can read and correct it.

Four things follow.
No agent starts a run, picks a ticket, answers a decision, approves a gate or merges, and the operator does.
A recurring job is a trigger that the operator owns and that starts task-scoped runs, and the trigger decides nothing.
The wrapper, the Temporal worker, the runner, n8n, the model gateway and a future scheduler or worker daemon are infrastructure and not agents, and they may run for years.
Another factory, a script or an agent session on a person's machine may act for the operator, only for the task it was started for and with a credential that the operator holds or granted for that task.

### Short-term target: one VM, no sandbox, shared by a team

![Short-term target](docs/diagrams/02-short-term-target.drawio.svg)

**One VM.**
The VM is reprovisioned for this system and shared with developers.
It is described by its CPU and RAM, and that size caps how many agents can be active at once.
It holds one factory and one AI workspace, and the workspace references repositories checked out on the VM.
Several people reach the same factory and see the same runs, and until sign-in is built the deployment trusts whoever can reach it.
The board comes with the operations side.
The first project the AI workspace serves is this repo, so the factory can dogfood itself.
Those checkouts are part of provisioning and follow `main`.
The internal dev and test platforms are outside the VM.

**Execution without a sandbox.**
The runner dispatches over a channel to an agent session manager on the same VM.
The session manager runs an agent in a per-run git worktree cut from the provisioned checkouts, and the agent runs against its own Docker stack.
The agent runs as the one host user that the dispatch channel is configured for, so every person's runs share that user until own-user runs are built, and the worktree is a directory and not a jail.
This is a resource decision: a sandbox per run needs memory and disk for each run's tooling and stack, and the VM cannot carry that for several runs.
It is the main place we diverge from a typical cloud agent platform, and the cost is weaker isolation, a shared host for credentials, and one agent at a time.

**Resource locks.**
A run can need something only one run, or a few runs, can use: a Docker stack slot, the shared dev stack, a range of ports it exposes for testing.
This extends `shared-domain-locks.md`: a lock type has a capacity (for example Docker stack slots up to 3, the shared dev stack 1), the wrapper records which run holds which slot, and a port registry shows which ports a run has exposed.
A lock is released when the run ends or when cleanup reclaims it.
The numbers are proposals and are open questions below.

**One agent at a time.**
The short-term target assumes one run agent at a time, plus one agent that keeps the shared dev stack stable.
Worktrees and Docker stacks are cleaned up periodically as agents work, so disk and ports do not fill.
Cleanup is a recurring job of the platform and is not part of a run.

**Takeover and handback.**
A developer can take a running session over and hand it back, so they can apply their own skills and tools on the remote agent.
The headless agent stops, the worktree and session are kept under a lease, the developer attaches as themselves and not with the run's token, and on handback the workflow continues from the branch as it now stands.
`run-takeover.md` holds the design, and none of it is built.
The direction replaces it with a live handoff: a new interactive Claude session started through `hc` from a handoff packet, instead of taking over the headless one.
That is a later epic.

**Platform environment.**
The shared dev environment (Tilt in the first platform) follows `main`, or `main` moved to the branch under test, and a platform operator keeps it stable for testing a feature, in person or through a script or agent session started for that task.
It sits outside any run.
The code host (GitHub by default, GitLab as an option), the internal dev platform and the test platforms are outside the VM.

**Shared agent state.**
The control plane owns what people need to see, and the execution plane owns what only the running agent needs.
How much of the second kind is shared is left to `shared-agent-state.md`.

### Validation after the factory

The short-term diagram shows a shared dev environment kept stable by a platform operator, which is the coupled version.
The direction is that the factory's job ends at a merged change, and validation happens in the platform's own environments and pipelines, with roll-forward on failure.
`post-factory-validation.md` holds the intent.

### What a typical cloud agent platform looks like

A typical platform has a stateless control plane with durable state: an API gateway and auth, a session service, a workflow engine, a scheduler with quotas, and metering.
It places each run in an ephemeral sandbox, a container or microVM that clones the repository fresh, runs the agent and its tools, and is destroyed or snapshotted at the end.
Services around the sandbox mean it holds no long-lived secret: a model gateway keeps the provider keys, an egress proxy restricts the network, a credential broker issues short-lived repository tokens, and an artifact store keeps logs and snapshots.
Questions and approvals travel up from the sandbox as events, and answers come back down.
Two variants are common: the agent loop runs inside the sandbox, or it runs in the control plane and calls a tool API into the sandbox.

| Typical part | Ours in the short term | State |
| ------------ | ---------------------- | ----- |
| API gateway and auth | n8n webhooks and the wrapper, a token entered per run | Partial |
| Session service and database | Temporal history and run records on a host volume | Equivalent |
| Workflow engine | Temporal workflow with approval gates | Equivalent |
| Scheduler and quotas | One agent at a time, resource locks proposed | Partial |
| Metering | Per-step usage panel and a run budget | Equivalent |
| Sandbox | Per-run worktree and the run's own Docker stack | Weaker |
| Model gateway | None, the person's token is staged per run | Missing |
| Credential broker | Run token handle held in wrapper memory | Partial |
| Egress proxy | None | Missing |
| Artifact and snapshot store | Run artifacts on a host volume, no snapshots | Partial |
| Git provider and rollout | A code host adapter, a shared dev environment, rollout platforms outside the VM | Equivalent |

### Long-term goal: a factory that builds itself, on a central control plane and many worker VMs

![Long-term target](docs/diagrams/03-long-term-target.drawio.svg)

The goal is that the factory builds itself: the cutover epic moves this repo's own work from a person's supervising agent to the factory, from a released version of the engine, once the engine is stable.
The factory stays one engine whose project layers can live in repositories of their own.

The control plane stays central and stateless apart from its durable state.
A scheduler with a worker registry places each run on a worker VM that has free capacity.
Each worker VM runs a worker daemon that reports its capacity, starts and stops sandboxes, and enforces limits on CPU, RAM, disk, time, network and ports.
A sandbox holds the agent, its tools, a fresh clone and its own dev stack, and is destroyed or snapshotted when the run ends, or kept for a live handoff when a developer continues the run.
Shared services serve every sandbox: a model gateway, an egress proxy, a credential broker, an artifact and snapshot store, and a repository mirror cache.
Git and the rollout environments stay outside the worker VMs.

With the short-term target on one VM, this is the same design scaled out: the single VM becomes one worker, and the dispatch channel becomes the worker daemon.

### The seam

The runner calls a harness with an adapter input and receives an adapter output.
`SFCT_HARNESS` chooses the harness, `fake` for tests and the herdr-core dispatcher for the first platform.
A sandbox harness implements the same interface, so the workflow, the gates and the control plane do not change.
Another agent session manager (another wrapper or runtime) is another harness behind the same interface.

## Validation

- Harness contract tests run the same cases against every harness, so a new harness proves it honours the adapter input and output, cancellation and cleanup.
- The mock stack (`scripts/stack.sh mock up`) keeps proving the control plane without an execution plane.
- `scripts/check-token-leak.sh` keeps failing the build if a run token appears where it must not, and a sandbox harness must pass it unchanged.
- Lock tests (exclusive and capacity locks, release on every end state, lease expiry) belong to `shared-domain-locks.md` and extend to the Docker stack and port locks.

## References

- [docs/system-design/direction.md](docs/system-design/direction.md): the parts and epics of the direction, and which parts of the alignment report (PR #180) it carries.
- `docs/diagrams/01-system-context.drawio.svg`, `02-short-term-target.drawio.svg`, `03-long-term-target.drawio.svg`
- `docs/guides/platform-provisioning.md`: the three repos and the settings that wire a platform.
- `docs/system-design/per-run-token.md`: the run token handle and the dispatch harness.
- `docs/system-design/pipeline-driven-workflow.md`: how the workflow runs the pipeline's step list, and how artifacts pass between steps.
- `docs/system-design/run-takeover.md`: takeover and handback, designed and not built, and replaced as the direction by the live handoff in `direction.md`.
- `docs/system-design/shared-domain-locks.md`: lock types, leases and cached domain state.
- `docs/system-design/shared-agent-state.md`: which agent state is shared, intent only.
- `docs/system-design/post-factory-validation.md`: validation outside the factory, intent only.
- `stacks/README.md`: the running system, its ports, stacks and profiles.
- `docs/system-design/sdlc/README.md`: the phases a run moves through, who owns what, and the artifacts each phase owes, with a page per phase.
- `python/agent_runner/harness/hc_dispatch.py`: the harness for the first platform.

## Open Questions

Shared agent state and validation after the factory keep their own open questions in their documents.

- What are the lock limits and where does lock state live?
  Docker stack slots (3?), the shared dev stack (1), a port range per slot.
  The wrapper keeps the registry in `shared-domain-locks.md`, so the question is what happens to a lock when a run dies without cleanup.
- What is the contract for a human-in-the-loop point raised from inside a session?
- What server size do we plan for, and how many concurrent runs with their own Docker stacks must it carry?
- Is member-owned execution a requirement or a means?
  If usage must be attributed to the person's own token, a sandbox still has to receive it, and if it was only a way to avoid shared credentials, a model gateway removes the need.
- What tells us to move to sandboxes: two runs wanted at once, a run touching another run's files, a security review, or a second team?
- Should agent-lab be carved into domains, such as operational, pipeline executor, factory engine, self-improvement and UI, and where would the lines go?
  Deferred: nothing is locked yet.
  The product sides come from `direction.md`, the code areas from the eight in `workspaces/agent-lab/domains.yaml`, and self-improvement has no code yet.
  The boundaries that hold today are the separate services, the port contract and the harness seam.
  Revisit when one of these is true:
  - the first metrics story merges, or self-improvement resumes;
  - changes keep touching three or more `domains.yaml` areas, or two pages claim one part;
  - a second project layer or a second team appears;
  - the cutover epic starts.
  When a map is locked, pick a word other than domain or engine, since both are glossary terms, and hold the map with an import test that checks import direction rather than product area.

## Out of Scope

- The low-level state machines of a run, the per-run job lifecycle on the host, and the token handle lifecycle: these come next, once the concepts here are agreed.
- The SDLC phases after merge, which have no design yet.
- The worker scheduler, placement policy and autoscaling for the long-term goal.

## Rollout / Migration

1. Harden the shared host: takeover with a lease, rootless Docker in place of broad Docker access, a naming and port scheme for per-run stacks, and the lock extensions.
2. Add a container harness on the same VM behind the same interface, with resource caps and a fresh clone instead of a worktree, to prove the seam without new hardware.
3. Move credentials out of the run: a model gateway and a repository token broker replace the staged token and the runner's key.
4. Move execution to a pool of worker VMs with a worker daemon, a scheduler with a worker registry, and quotas.
