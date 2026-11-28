---
status: draft
date: 2026-11-28
updated: 2026-11-28
issues: []
scope: [workflow, runner, stack]
---

# Phase 4: execute

This phase is one part of the SDLC framework: the vocabulary, ownership, task attributes and the artifact store are in [README.md](README.md).

Not designed beyond the contract below.
Dispatch by domain, the Docker stack, hot reload and migrations come next as their own design.

## Contract

Inputs and outputs for every phase are in [artifacts.md](artifacts.md#what-a-phase-reads-and-writes).

Purpose: make the change the spec describes, in the run's own worktree and Docker stack.
The platform requires: the locks the spec's `needs` name are taken before anything comes up, and the change matches the spec.
Gate: none by default, and a person is asked only when the agent raises a point it cannot settle. Optional gates by `sensitivity`.
Required artifacts: the change itself (a branch of commits on the pinned base), `execution.md` (what was built, what was checked, what is left), and the trace.
Team fills: the implementing agent, its skills, and its working rules, such as test first for a `fix`.
Execute never pushes to the main branch and never opens the merge request.

## Deferred: live session state and mid-session questions

Version one is turn based: a session runs to the end, writes artifacts and exits, and a person answers between sessions.
That fits investigation and shaping, but it hides what a long execution session is doing, and it cannot let the agent stop and ask.
This section records the intended direction and builds none of it.

What exists today: the hc harness runs `claude -p --output-format stream-json --verbose` and writes `events.jsonl` inside the sandbox.
The runner replays that file into the trace only after the session ends, so a run page cannot show a session while it works.
Nothing in the hc path calls the `progress` callback, and the job state holds one `progress` value that the page does not read.

The aim is that a person can follow the worker and step in:

- **State feed.**
  A running job publishes a small ordered event list: the task list the agent keeps, the current task, tool activity counts, the last message, and any file the agent writes under `work/artifacts/`.
  The runner serves it as `GET /jobs/{job_id}/events?after=<n>`, the wrapper proxies it behind the same n8n webhook front door, and the run page polls it.
  Events carry no raw tool output, and the runner redacts the run token before storing them.
- **Task list as the progress signal.**
  The execution stage follows a plan, and a plan following workflow typically keeps two records of it: the agent's task list (todos) and a ledger file in the worktree that names each completed task and its commits (the superpowers plugin writes `.superpowers/sdd/<plan>/progress.md`, for example).
  Which workflow the workspace uses is its own choice, and the engine reads only the stream and a configured ledger path.
  The task list appears in the event stream as `TodoWrite` tool calls, and the ledger is a file the runner can read.
  Both are agent written and the agent can be wrong, so the page labels them "reported by the agent".
  The engine's own checks (the commits on the branch, the validation results) stay the evidence, as in `evidence-scoring.md`.
  Whether the stream carries `TodoWrite` in the pinned Claude Code version, and whether a headless session writes the ledger, is not checked.
- **Mid-session question.**
  The agent raises a question, the session pauses, a person answers on the run page, and the session continues with the answer.
  The question uses the same shape as a decision card in `decisions.json`: a title, why it matters, options with trade-offs, a recommendation and free text.
  The workflow holds it as a gate, so a restart or a cancel keeps working, and the answer is stored as an engine artifact (`answers.vN.json`) like any other.
- **Transport.**
  Three ways to pause and resume are possible, and none is chosen:
  1. The Claude Agent SDK with a permission or tool callback that intercepts the agent's question tool, posts it to the runner and waits for the answer.
  2. A long lived `claude` process fed by stream-json input, where the answer is sent as the next user message.
  3. The current turn model, where the session ends with a question artifact and the next session resumes with the answer in its prompt.
  Option 3 needs the least new machinery and is what version one already does between rounds.
  Options 1 and 2 keep one live session, which matters when a session holds a hot reload stack or a long build that a restart would throw away.
  The choice needs a spike against the pinned Claude Code version, because the session flags the harness uses today (`-p`, `--no-session-persistence`) shape what is possible.
  **Spike result for option 2 (2026-11-27, Claude Code 2.1.328, one run on the owner's machine).**
  `claude -p --input-format stream-json --output-format stream-json --verbose --no-session-persistence` stayed alive after its first reply, took a second user message sent 12 seconds later on stdin, and answered it with a second `result` event, all in one process.
  So a person's answer can be delivered as the next user message without ending the session, and `--no-session-persistence` does not get in the way.
  Not yet checked: whether a run that is waiting for a person survives a runner restart (the process would not), whether `TodoWrite` events appear in the stream, how the agent's own question tool behaves under `-p`, and what the idle process costs.
  The next step is to pick between option 2 and option 3 on those open points, and a build still waits for the execution stage.
- **Hooks.**
  Claude Code hooks (tool use, task list and stop events) are the lightest way to produce the state feed without the SDK: a hook in the workspace `settings.json` appends an event to a file the runner tails.
  A hook only reports and never decides, so it adds no new way for a session to act.

Why it is deferred: stages 1 to 3 are specified around gates between sessions, and a live channel is a second control path through the runner, the wrapper and the workflow.
It earns its place when execution sessions run long enough that a person cannot wait for the end to see them, which is the execution stage, not stage 1.
The decision card shape, the artifact store and the gate are reused unchanged, so nothing in stage 1 blocks it.

## Open Questions

- Which transport carries the live state feed and the mid-session question (Agent SDK callback, stream-json input, or the turn model), and what the pinned Claude Code version allows.
- Whether the task list in the stream and a workflow's ledger file are reliable enough to show as progress, or only as hints.

## Out of Scope

- Dispatch by domain, the Docker stack, hot reload and migrations, which are this phase's own design.
