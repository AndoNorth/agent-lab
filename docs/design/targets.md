---
status: draft
date: 2026-11-23
updated: 2026-11-23
issues: []
scope: [runner, wrapper, web, n8n, workspace]
---

# Run targets: which repo and working directory a run works on

## Problem

Every run works on one repo, and that repo is fixed for the whole stack.
`AIATM_GIT_CLONE_URL` (runner clone), `AIATM_GITHUB_REPO` and `GITLAB_PROJECT` (the n8n code host, which opens the merge request) are process settings, and the job request only carries a base and a branch.
So the lab stack can only ever work on the sandbox repo, and pointing it at `syntrix-code` would repoint every run.
The factory is meant to launch from an AI workspace that knows all the Syntrix repos, with most changes in `syntrix-code` (backend and frontend services), using each repo's own context.

## Goals

- A run names a target, and optionally a working directory inside it, and the Start page offers both.
- The sandbox stays a target, so the smoke test keeps working, and `syntrix-code` is a second target.
- The session starts in the AI workspace, with the target repo checked out beside the workspace context, and the repo's own `AGENTS.md` and docs load as context.
- Other Syntrix repos are readable for context during a run, and only the target can be changed.
- A run with no target behaves as it does today.

## Non-Goals

- More than one target repo changed in a single run (a cross repo change is a later step).
- Choosing the target from ticket text or labels.
- Per target models, tokens or budgets: the member's token and the run's budget apply.
- Replacing the file tracker with Jira for `syntrix-code`.

## Design

### Target registry

`targets.yaml` lives in the AI workspace repo (`cs-agent-lab-support`), beside `roster.yaml`, and changes through a reviewed merge request.
The runner and the wrapper read it from `AIATM_HC_WORKSPACE`, so the client never supplies a URL.

| Field | Meaning |
| ----- | ------- |
| `id` | Short slug, the value the Start page sends (`sandbox`, `syntrix-code`) |
| `name` | Display name |
| `kind` | `sandbox` or `real`. A `real` target always requires plan approval and opens a draft merge request |
| `project` | Code host project path, for example `cs-global/.../syntrix/syntrix-code` |
| `base` | Default base branch |
| `mirror` | Optional mirror name under `/opt/agent-lab/repos/syntrix` (`runbooks/syntrix-mirrors.md` in the lab docs), used for the read clone |
| `workdirs` | Suggested working directories, for example `backend/services`, `ui` |
| `context` | Paths the first prompt tells the agent to read first, for example `AGENTS.md` |
| `read_repos` | Other targets offered read only for context |
| `write` | `true` when the run may push and open a merge request. `false` means plan only |

### Run input

The run start request gains `target` (an id) and `workdir` (a relative path).
Both are plain values and not secrets, so they travel in workflow input.
The wrapper resolves `target` through the registry and refuses an unknown id at start, as `roster.md` does for `agent_id`.
`workdir` must be relative, contain no `..`, match a conservative character set, and exist in the checkout, or the step fails before the session starts.

### Runner

- `Repo` in the job request gains `url` (resolved from the target, never from the client), `project` and `workdir`.
- The clone reads from the mirror when the target has one, so a read needs no credential and starts from the last sync, and it pushes to the real remote with the target's write credential.
- The session starts in the workspace worktree, with the target at `work/project`, and `--add-dir` for each `read_repos` mirror.
- Claude Code loads `AGENTS.md` files from the working directory upward, so a run started in `work/project/<workdir>` still sees the repo root context.
- Edits outside `work/project` are denied by the workspace settings, so read repos stay read only.

### Code host

The n8n code host workflows read `GITLAB_PROJECT` from the environment.
They take the project from the request instead, with the environment value as the default, so existing runs are unchanged.
The merge request title and body name the target and the working directory.

### Start page

The page gains a target select (default `sandbox`) and a working directory field with the target's `workdirs` as suggestions.
A `real` target shows that a draft merge request will be opened.

## Validation

- Unit tests: registry parse and schema, unknown target refused, `workdir` validation (absolute, `..`, symlink escape, missing).
- A runner test that the clone URL comes from the registry and that a client supplied URL is ignored.
- A harness test that `--add-dir` is passed for each read repo and the working directory is correct.
- An n8n workflow test that the project comes from the request and falls back to the environment.
- The leak check still passes.
- E2E: the `ASCII-1` change on `syntrix-code` from the UI, with a draft merge request, and the sandbox run unchanged.

## Open Questions

- Does the registry live in the workspace repo or in the factory repo, as the roster question asks?
- Is the read clone taken from the mirror, or from the remote with a credential held by the runner?
- Which working directories does `syntrix-code` offer first (backend services, UI)?
- Which credential opens merge requests on `syntrix-code`: the operator's key for a first test, then the service account?
- Where do tickets for `syntrix-code` come from before Jira: seed entries in the file tracker?
- How large is a `syntrix-code` clone, and is a shallow or partial clone needed for run start time?

## Out of Scope

- Multi repo changes, ticket label routing and per target budgets.

## Rulings

| Ruling | Cost if wrong |
| ------ | ------------- |
| The registry is reviewed workspace content, and the client sends only an id | A registry change is a merge request away, and a wrong entry sends runs to the wrong repo |
| A `real` target always needs plan approval and a draft merge request | Slower for trusted changes, and easy to relax later |
| The project comes from the request with an environment default | Two sources of truth until the default is retired |

## References

- `python/agent_runner/models.py` (`Repo`), `python/agent_runner/jobs.py`, `python/agent_runner/workspace.py`
- `workflows/lib-gitlab-request.json`, `stacks/ticket-agent/compose.yaml`
- `per-run-token.md` in this directory, and in the lab docs `roster.md` and `runbooks/syntrix-mirrors.md`
