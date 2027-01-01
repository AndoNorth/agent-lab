---
status: in-progress
date: 2026-11-23
updated: 2026-11-23
issues: []
scope: [runner, wrapper, web, n8n, workspace]
---

# Run targets: which repo and working directory a run works on

## Problem

Every run works on one repo, and that repo is fixed for the whole stack.
`SFCT_GIT_CLONE_URL` (runner clone), `SFCT_GITHUB_REPO` and `GITLAB_PROJECT` (the n8n code host, which opens the merge request) are process settings, and the job request only carries a base and a branch.
So the lab stack can only ever work on the sandbox repo, and pointing it at another repo would repoint every run.
The factory is meant to launch from an AI workspace that knows a deployment's repos, with most changes in one application repo (backend and frontend services), using each repo's own context.

## Goals

- A run names a target, and optionally a working directory inside it, and the Start page offers both.
- The sandbox stays a target, so the smoke test keeps working, and a real repo such as `example-code` is a second target.
- The session starts in the AI workspace, with the target repo checked out beside the workspace context, and the repo's own `AGENTS.md` and docs load as context.
- Other repos of a deployment are readable for context during a run, and only the target can be changed (read access is deferred, see Out of Scope).
- A run with no target behaves as it does today.

## Non-Goals

- More than one target repo changed in a single run (a cross repo change is a later step).
- Choosing the target from ticket text or labels.
- Per target models, tokens or budgets: the member's token and the run's budget apply.
- Replacing the file tracker with Jira for a real target.

## Design

### Target registry

`python/targets.yaml` lives in the factory repo and is baked into the wrapper and runner images, so both read the same file (`SFCT_TARGETS_FILE` overrides the path).
The shipped file holds only the sandbox. A deployment keeps its real targets in its own file, outside this repo: `SFCT_TARGETS_HOST_FILE` names it on the host and the compose stack mounts it at `/config/targets.yaml`, which `SFCT_TARGETS_FILE` names inside the containers. `scripts/stack.sh` builds the code host allow list from the same file.
`SFCT_TARGETS_HOST_FILE` on a live GitHub stack must name only the repo of `SFCT_GITHUB_REPO`; `stack.sh up` refuses otherwise.
A target's `verify` commands go into a dispatched session's prompt and allow list, each as written, and only plain commands can be approved (see `verify_rules` in `hc_dispatch.py`).
It changes through a reviewed merge request, and the client never supplies a URL.
The AI workspace carries the repos' context and skills, and the registry is a factory concern because the factory resolves targets before it dispatches.

| Field | Meaning |
| ----- | ------- |
| `id` | Short slug, the value the Start page sends (`sandbox`, `example-code`) |
| `name` | Display name |
| `kind` | `sandbox` or `real`. A `real` target should always require plan approval and open a draft merge request (not enforced yet) |
| `project` | Code host project path, for example `group/example-code` |
| `base` | Default base branch |
| `mirror` | Optional mirror name under the mirror root (`SFCT_MIRROR_DIR`, kept current by the deployment's mirror sync), the clone source |
| `workdirs` | The working directories the Start page offers (`.` is the whole repo) |
| `context` | Paths the first prompt tells the agent to read first, for example `AGENTS.md` |
| `read_repos` | Other targets offered read only for context (recorded, not used yet) |
| `verify` | Commands a run executes from the repo root before it hands back, in order. A run whose pipeline lists `baseline` also runs them once on the pinned base commit with no model, and keeps the result as `baseline.json` (below) |
| `baseline` | Optional. `require_green: true` fails a run whose base commit is red or unfinished on the `verify` commands. Off by default, so a red base is only shown at the plan and spec gates |
| `mr` | Optional. How the merge request is written: `title` and `body_prefix` templates over `{key}`, `{number}`, `{title}`, `{type}`, `{context}` (any other placeholder is refused at load), `default_type`, `default_context`, `label_types` (issue label to type) and `types` and `contexts` (the allowed lists, copied from the target repo's rule because a deployment carries the registry alone; a plan value outside them is skipped). `type` and `context` come from a `Type:` or `Context:` line of the approved plan, else `type` from the labels, else the defaults. Without `mr` the title is `KEY: title` and the body is unchanged. A run that names no target uses the default target's `mr` block, though it still reaches the stack's default project |
| `write` | `true` when the run may push and open a merge request. `false` means plan only |

### Run input

The run start request gains `target` (an id) and `workdir` (a relative path).
Both are plain values and not secrets, so they travel in workflow input.
The wrapper resolves `target` through the registry and refuses an unknown id at start, as `roster.md` does for `agent_id`.
`workdir` must be relative, contain no `..`, match a conservative character set, and exist in the checkout without a symlink escape, or the step fails before the session starts.
The wrapper turns the target into plain values (`id`, `project`, `workdir`) at start, and the target's `mr` block, or the default target's when the run names none, as `mr_format`, so the workflow and the activities never look the registry up again, and a read only target is refused at start.
Activities add `project` to the code host calls and `target` and `workdir` to the runner job.

### Runner

- `Repo` in the job request gains `target` and `workdir`.
  The runner resolves the mirror and the code host project from its own copy of the registry, so a client supplied URL is never used.
- The clone starts from the bare mirror, which makes it fast, then sets `origin` to the real remote (`SFCT_GIT_HOST_URL` plus the project) and fetches the base and the run branch from it.
  The run therefore starts from the latest `main` and not the last mirror sync, a rework round finds the pushed branch, and pushes go to the real remote with the runner's credential.
  A missing mirror fails the job as `git_failed`.
- The workspace is a sparse cone: the repo root files, the files of each parent directory of the working directory, and everything under it.
  Copy back is limited to that scope, so files outside it are never deleted.
- The first prompt names the working directory and lists the target's `context` files to read first.
- Claude Code loads `AGENTS.md` files from the working directory upward, so a run in `work/project/<workdir>` still sees the repo root context.
- The compose stack mounts the mirrors read only at `/mirrors` (`SFCT_MIRROR_DIR`).

### Code host

The GitLab request library takes the project from the request (`ctx.input.project`), with `GITLAB_PROJECT` as the default, so existing runs are unchanged.
The project must be `GITLAB_PROJECT` or on the `GITLAB_PROJECTS` allow list, which `scripts/stack.sh` builds from `targets.yaml`, so no request reaches another project.
The merge request title and body naming the target and working directory are not built yet.

### Start page

The page reads `GET /targets` (through the `api-targets` workflow) and, when there is more than one target, shows a repo select and a working directory select fed by the target's `workdirs`.
A read only target cannot be started.
With only the sandbox the page sends the same request as before.

### Starting working directories

A real application repo can offer `.` (whole repo) and its service and frontend areas, so a first pass can aim at one of them.
These are proposals from the repo layout and are meant to be edited in the deployment's `targets.yaml` once the real layout is checked on a checkout.
The other repos a deployment names (for example its deploy and chart repos) are registered read only with the whole repo as the one working directory.

## Validation

- Unit tests: registry parse and schema, unknown target refused, `workdir` validation (absolute, `..`, symlink escape, missing).
- Runner tests with real git: a clone from a stale mirror gets the latest base from the real remote, a rework round finds the pushed branch, and a job pushes to the code host project and not the mirror.
- A harness test that the first prompt names the working directory and the context files.
- A workflow test that the project comes from the request, falls back to the environment, and is refused when it is not allowed.
- The leak check still passes.
- `scripts/check-targets.sh` (run by the `verify-sfct-workflow` skill) and the "Run targets" journey of `verify-sfct-web` prove the route, the refusals, a targeted run and the Start page on the mock stack, with the `fake` harness and no Claude.
- E2E: a small change on a real application repo from the UI, with a draft merge request, and the sandbox run unchanged.

## Open Questions

- Are the proposed working directories of each real target right once checked against a real checkout?
- Which credential opens merge requests on a real target: the operator's key for a first test, then the service account?
- Where do tickets for a real target come from before Jira: seed entries in the file tracker?
- How large is a real target's clone, and is a shallow or partial clone needed for run start time?

## Out of Scope

- Multi repo changes, ticket label routing and per target budgets.
- Read access to the `read_repos` during a run (`--add-dir`) and the draft merge request and plan approval rule for `real` targets, both still to build.

## Rulings

| Ruling | Cost if wrong |
| ------ | ------------- |
| The registry is reviewed factory content, and the client sends only an id and a working directory | A registry change is a merge request away, and a wrong entry sends runs to the wrong repo |
| The clone fetches the base and branch from the real remote after cloning the mirror | Run start needs the code host to be reachable, in exchange for always starting from the latest `main` |
| A `real` target always needs plan approval and a draft merge request | Slower for trusted changes, and easy to relax later |
| The project comes from the request with an environment default | Two sources of truth until the default is retired |

## References

- `python/agent_runner/models.py` (`Repo`), `python/agent_runner/jobs.py`, `python/agent_runner/workspace.py`
- `workflows/lib-gitlab-request.json`, `stacks/ticket-agent/compose.yaml`
- `per-run-token.md` in this directory, and in the deployment's docs its roster and mirror runbook

### Baseline of the base commit

A pipeline that lists `baseline` after `prepare` runs a runner job with no model before any model step.
The job clones the pinned `base_sha`, runs each `verify` command through a shell from the repo root with a minimal environment (no runner secret), and stores the engine-written artifact `baseline.json`.
It holds, per command, the exit code, a result of `pass`, `fail` (exited non-zero), `crash` (killed, or the shell could not run it) or `timeout`, the duration and the output tail.
`status` is `complete` when every command finished, and `incomplete` when one crashed or timed out.
Only a complete baseline is cached, by target, `base_sha` and a hash of the command list, and the next run of the same three reuses it (`reused: true`).
The plan and spec gates carry the result: how many checks are already red, that the baseline is incomplete, or that there is no baseline (no `verify` commands, no pinned commit, or the job failed).
None of these fails the run unless the target sets `baseline.require_green`.
Not built yet: a `junit` parser for the failing check names (a check is one command, scored by exit code), and scoring a run against the baseline (the `validate` step, slice B1).
