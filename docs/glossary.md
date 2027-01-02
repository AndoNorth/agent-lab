# Glossary

The project's own words, so people and agents mean the same thing by them.
Use these terms in docs, code comments, issues and PRs.
Where a word has more than one sense, the entry says which to use, and an ambiguous word is written with its qualifier: "Temporal worker", "n8n workflow".

## The system

| Term | Meaning |
| ---- | ------- |
| agent-lab | The whole system: a shared engine that people use together to run coding agents as durable, reviewable runs, that improves its own AI workspace and is meant to build itself. "The factory" for short. The first pipeline takes a ticket to a merge request, and that is a pipeline, not the name of the system. |
| Engine | The part of this repo that runs the factory: `python/` (wrapper, Temporal workflow, agent runner, gateway), `web/` and `workflows/`. It owns the step types, schemas, gates, the run record and the UI. |
| AI workspace | The repo a dispatched agent session starts in: `AGENTS.md`, agents, pipelines, `domains.yaml`, `locks.yaml`, skills, repo cards. Started from `workspace-template/`, one per deployment. "Workspace" alone means this. |
| Workspace template | `workspace-template/`, the generic example AI workspace in this repo. It names no host, account or product. |
| Project layer | What one project adds on top of the workspace template: its repo cards, domains, pipelines, tools and checks. The AI workspace is the template plus a project layer. This repo's own layer, `workspaces/agent-lab/`, is the first, and `scripts/build-workspace.sh` builds a deployed copy from the template plus a layer. |
| Direction | The plan that turns the proof of concept into a shared factory that improves its workspace and then builds itself, in `docs/system-design/direction.md`. It is carried by epics. |
| Epic | A GitHub issue from the epic template (`.github/ISSUE_TEMPLATE/epic.md`), with the `epic` label, a `theme:` label and its pieces as a list. The direction's epics are listed in [direction.md](system-design/direction.md). |
| Operations side | Partly built. The part of the web app people use to run work together: the board (at `/board`, with the actions of each card's state and a strip of four tiles), the runs and the flow view at `/resources` are built; the host, per-run and Claude resource blocks are planned. |
| Self-improvement side | Planned, not built. The part of the web app that shows the AI workspace's tools, pipelines and state, and the lessons and suggestions that runs produce. A suggestion arrives as a pull request on the workspace. |
| Lesson | Planned, not built. A fact the engine already records, repeated enough to count, such as the same CI check failing in three runs. A lesson points at one suggestion. See [improvement.md](system-design/improvement.md). |
| Suggestion | Planned, not built. A change to the AI workspace that the factory proposes from the lessons of runs, as a pull request that a person reviews. |
| Dispatch tag | Planned, not built. The run id put on an agent session, its process scope, its worktree folder and its model usage when a run is dispatched, so the factory's share of a machine and of the allowance can be measured. |
| Release | A versioned engine: a `vX.Y.Z` tag with release notes made from pull request titles, started by a person with the Release workflow ([docs/guides/releases.md](guides/releases.md)). "Version" alone means the engine's. |
| Cutover | The step where the factory takes over building this repo from the supervising agent. A later epic. |
| Operator repo | The deployment's own repo: runbooks, the inventory of hosts and accounts, and the scripts that stage and start the stack. It is the operator's repo. |
| Operator | The one standing role of the factory: the person or people who run a platform, start runs, answer decisions, approve at gates and merge. Several people can hold the role. It is a role and not a program, and an agent never holds it. |
| Task-scoped agent | An agent in any role (worker, scout, manager, reviewer) lives only for one task or run. It starts with its inputs, ends with its outputs and keeps nothing between runs. What must last goes in the run record, a ticket or a file. A schedule the operator owns, or another factory, may start one on the operator's behalf, and no agent decides by itself to start a run. The wrapper, the Temporal worker and the runner are services and not agents. |
| Platform | One deployment of the factory: a host that runs the stack, an AI workspace and the repos agents work on. |
| Platform environments | The dev, test and prod environments a merged change rolls through. They are outside the factory. |
| Target | The repo, and optionally a working directory in it, that a run works on. Chosen at Start. |
| `SFCT_` | The prefix of every factory setting (environment variable). |

## Planes

| Term | Meaning |
| ---- | ------- |
| Control plane | What decides, remembers and gates: the web app, n8n, the wrapper, the Temporal workflow and worker, and the agent runner. |
| Execution plane | Where an agent edits files and runs commands: the dispatch channel, the agent session manager, and a per-run worktree with the run's own Docker stack. |
| Dispatch channel | How the agent runner reaches the execution plane. Today an `hc` connection to herdr-core. |
| Agent session manager | The runtime on the execution host that starts and watches agent sessions. Herdr-core today, and another wrapper or runtime could replace it. |
| Harness | The adapter the agent runner calls to run a session, with one input and one output. `SFCT_HARNESS` chooses it (`fake` for tests, a dispatch harness for a real host). A sandbox would be another harness. |
| Agent runner | The control-plane service that runs one step at a time through a harness, owns the artifact store and returns results. |
| Agent session | One headless agent process doing one step (`claude -p` today). |
| Worktree | The per-run git worktree, cut from the provisioned checkout, that a session works in. It is a directory, not a jail. |
| Run's own Docker stack | The Compose stack an agent brings up for its own testing. Not the factory's stacks. |
| Resource lock | A claim on something a few runs can share: a Docker stack slot, the shared dev stack, a port range. |
| Takeover, handback | A developer stepping into a running session and giving it back. Designed, not built, and the direction replaces it with a live handoff. |
| Live handoff | Continuing a run in a new interactive Claude session started through `hc` from a handoff packet, not by taking over the headless session. A later epic, not built. |

## Runs

| Term | Meaning |
| ---- | ------- |
| Run | One pass of one ticket through a pipeline, with a durable run record. |
| Run record | Everything a run produced and decided: artifacts, answers, gate decisions, timings, tokens, outcome. |
| Pipeline | An ordered list of steps in the AI workspace (`pipelines/*.yaml`). The person who dispatches a run picks one at Start. |
| Phase | One of the five fixed stages of the SDLC: preflight, investigate, shape, execute, close. Write "phase", and do not write "stage". |
| Step | One entry in a pipeline today, such as `investigate` or `implement`. A step belongs to a phase. |
| Workflow | In a pipeline, a unit of work inside a phase. Today a step is one workflow. Always qualify the other two senses: "Temporal workflow" (the durable run orchestration) and "n8n workflow" (a tracker or code host operation). |
| Gate | A point where the run waits for a person to approve, answer or send back. |
| Decision | A choice the agent puts to a person at the shape gate, with options, trade-offs and a recommendation. As built, the agent never answers its own decisions. Designed, not built: the shaper rates each decision, the engine sorts by score, and each sits in one tier: `ask` (a person answers it), `agent` (the agent decides it and gives a reason) or `fact` (the ticket, the code, an ADR or an intent entry settles it, with a citation), all kept in a full list. The agent never decides a call that reverses an ADR or intent entry, touches credentials or security, or answers what the ticket asks, except in auto mode, where it may accept the spec above a confidence threshold. See [speccing-session.md](system-design/speccing-session.md). |
| Spec | The approved intent a run executes against. Its `factory` block names the domains, profile and needs. It is written as `spec.json` in one of two templates, decision cards or superpowers, chosen at Start and named by `spec_template` in a pipeline file (built, `workspace-template/spec-templates/`). Designed, not built: a version for each round ([speccing-session.md](system-design/speccing-session.md)). |
| Artifact | A named, versioned output of a step with one writer. |
| Artifact store | Where a run's artifacts live, on the runner. |
| Task attributes | `tag`, `size` and `sensitivity`, set early and read by later phases. |
| Preflight | The first phase: prove the run can start and pin the base commit. |
| Domain | An area of the code that a spec names, from `domains.yaml` in the AI workspace. Not a DNS domain. |
| Profile | Two senses. The stack profile (`mock`, `live`) chooses which services run. The spec profile (`backend`, `full-stack`, `docs`) says what a change needs. Say "stack profile" or "spec profile". |
| Design status | The `status` in a design's front matter: `draft` (being written), `placeholder` (intent only, to be designed), `in-progress` (being built), `implemented` (built) or `superseded`. |
| Run token | The dispatching person's own Claude token, entered per run. Held behind a handle, never in the run history. |

## Backends

| Term | Meaning |
| ---- | ------- |
| Tracker | Where tickets live: GitHub, JIRA, a file. |
| Code host | Where the repo and its merge requests live: GitHub, GitLab, a local bare repo. |
| Backend | One implementation of a port: GitHub, GitLab, JIRA, file or local. |
| Port | The fixed set of operations a tracker or code host must answer, so a backend can be swapped. `scripts/check-ports.sh` is the bar. |
| Merge request (MR), pull request (PR) | The same thing under two names. Say "merge request" in general, and "PR" for GitHub work such as this repo's own. |
| Integration key | The `X-Integration-Key` secret that calls into the factory's n8n webhooks and services must carry. |
| Inference gateway | The service every model call goes through. It counts tokens and enforces budgets and limits. |

## Stacks

| Term | Meaning |
| ---- | ------- |
| Stack | A Docker Compose stack. The factory has three: n8n, Temporal and ticket-agent (see `stacks/README.md`). Qualify the others: "the run's own Docker stack", "the shared dev stack". |
| Wrapper | The ticket-agent service that exposes the run API and holds the run token handle. |
| Temporal worker | The service that executes the Temporal workflow and its activities. Not an agent, and not a worker VM. |
| Worker agent | The `worker` agent definition in the AI workspace, the one that implements a change. |
| Worker VM | In the long-term goal, a machine that runs sandboxes for a central control plane. |
| Lab | The first deployment: a shared VM. Appears in operator docs. The project name, `agent-lab`, comes from it. A deployment is called a lab. |

## Names that predate these terms

These are kept because renaming them would break running systems or history.

- `ticket_agent` (the Python package), `stacks/ticket-agent/`, the `TicketToMrWorkflow` class and the `ticket-to-mr` Temporal task queue come from the first pipeline.
  Treat them as the factory's default pipeline code.
- "Stage 1" in the archived shaping design means the preflight, investigate and shape phases.
- The `verify-sfct-*` skills and the `SFCT_` settings keep their prefix.
