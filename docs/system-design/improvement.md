---
status: draft
date: 2026-12-30
updated: 2026-12-30
issues: [182]
scope: [web, workspace, metrics, wrapper, runner, code-host]
---

# Self-improvement side: the AI workspace in view, lessons from runs, and suggestions as workspace pull requests

Part of the Factory UX epic (#182), serving the self-improvement side of [direction.md](direction.md).
It reads the numbers that [metrics.md](metrics.md) defines, and it is the other side of the split web app from the operations side.

## Problem

The AI workspace decides how every run behaves: which agents exist, what the command guard allows, which checks a run should do before it hands back, what each repo card tells the agent.
Today nobody can see it from the web app, and nothing connects what runs keep hitting to the files that would stop them hitting it.

- A person has to open `workspace-template/` and `workspaces/software-factory/` in an editor to learn what tools a run has.
- Whether the deployed copy matches the repo is a file to read (`.deployed-from`) and a git log to compare. A copy that has fallen behind makes a run use rules the repo has already changed.
- A run that fails the same CI check, hits the same guard denial, asks the same question or is sent back for the same reason leaves that fact in its own record only. The next run meets it again.
- When someone does change the workspace, nothing shows whether the change helped.

## Goals

- Show the workspace clearly: its tools (agents, skills, guard, scripts and prompt packs), its pipelines and their steps, and its state (the deployed copy against the repo, the last build, the preflight result).
- Turn what runs keep hitting into lessons, and each lesson into one suggestion of a known kind: four kinds are designed here.
- Open each suggestion as a pull request on the workspace for a person to review. Nothing is applied silently, by this side or by anything it starts.
- Show whether a merged suggestion helped, by the metric it was meant to move, before and after.
- Build stories that deliver this in small steps, each shippable alone.

## Non-Goals

- The operations side (board, run list, run page, resources). Another design owns it. The two sides share the metrics API and the run links, nothing else.
- Editing a file in the browser. The side links to the file in the code host and opens a pull request, and a person edits there.
- Changing the engine's code or the run's pipeline logic. A suggestion changes workspace files only.
- Judging the quality of a model's answer. A lesson counts events the engine already records.
- Sign-in and who may approve a suggestion's pull request. The code host's own review rules apply, and the shared-use epic owns the rest.
- Growing the toolset (agent clients beyond Claude, project layers in their own repositories). A later epic does it; this design only leaves the room for it (see "Where a pull request goes").

## What exists today

Read from the files at this commit.

| Thing | Where it is | What it holds |
| ----- | ----------- | ------------- |
| Agents | `workspace-template/.claude/agents/`: `worker`, `shaper`, `investigator`, `observer` | One markdown file each, with `name`, `description` and `tools` in its front matter. |
| Skills | `workspace-template/.claude/skills/`: `to-spec`, `grill-with-docs` | One `SKILL.md` each. |
| Guard | `.claude/hooks/deny-dangerous.sh`, `dangerous-patterns.txt`, the layer's `local-patterns.txt`, and `permissions.allow` and `permissions.deny` in `settings.json` (the layer's `settings.add.json` is merged in) | Denied command patterns, and the commands a run may use without asking. |
| Scripts | `preflight.sh` and `platform-preflight.sh`, `test-guard.sh`, and `scripts/build-workspace.sh` in the engine repo | Checks that a session has what it needs, guard test cases, and the build of a deployed copy. |
| Pipelines | `workspace-template/pipelines/default.yaml`, `shaped.yaml`, `investigate-first.yaml` | A list of steps. A step has a `type` from the engine's 16 step types, and may name an `agent` and set `may_ask`. The engine parses the agent name and does not read it yet. |
| Repo cards, domains, locks | `repos/`, `domains.yaml`, `locks.yaml`; the layer's own `repos/ai-atm-n8n.md` | What an agent reads about a repo, including the layer card's "Check before handing back" and "Never" sections. |
| Run target and `verify` list | `workspaces/software-factory/targets.yaml` | The commands a run should execute before it hands back. The engine records the list and does not run it yet. |
| Prompt packs | None as workspace files | The plan and investigation prompts are Python modules in the runner (`plan_prompt.py`, `investigate_prompt.py`). The toolset epic is where they would move into the workspace. |
| The deployed copy | A folder outside the repo, built by `build-workspace.sh` | `.deployed-from` holds the 40-character commit the build used. `.git/sfct-managed` lists the files the build owns. The build commits only those, with the message `build: workspace-template and <layer> layer at <12 characters>`. |
| Preflight | The `preflight` step | A runner job with no model. Its step row's `last_error` carries the `FAIL` lines when it fails (metrics story 1 records that field in `run.json`). |

What the runs record that a lesson can use (details in [metrics.md](metrics.md)):

- A `watch_ci` row's `detail` holds `checks`, a list of `{name, state, summary}` from the code host, and `fix_attempts`. The workflow reads the names of the failing checks from it to tell the agent what to fix. `run.json` does not keep `detail` today.
- A gate row's `feedback` holds the text a person typed when they sent a plan or merge request back. `answers` on the next row holds the `{question, answer}` pairs that caused that iteration. `run.json` keeps neither today.
- `gate_actions` in `run.json` holds each action with its time, so the send-backs (`reject_plan`, `request_changes`) are countable now.
- Guard denials are not stored anywhere. Metrics story 6 adds them as `workspace_events`, by rule.

So three of the four lessons wait on a field the metrics build stories record, and the build stories below say which.

## The two screens people open first

The preview on the design card draws these on sample data.

1. **Workspace.** Three groups on one page.
   - State row: deployed from `<short sha>`, how many changes to the workspace paths the repo has since, when it was last built, whether any managed file differs from its build commit, and the last preflight result with its failing lines.
   - Tools: a table per kind (agents, skills, guard, scripts, prompt packs). Each row names the file, what it is for (the front matter's `description`), and its use: which pipelines name an agent, how many denials a guard rule gave in the window. Each row links to the file in the code host. Prompt packs show an empty group that names where the prompts live today.
   - Pipelines: each pipeline drawn as its chain of steps, with the agent and `may_ask` on each step, and under it the runs it had in the window, its first-pass success and its median cost. Clicking a step shows its time, failure reasons and gate waits from the metrics API.
2. **Suggestions.** A list ordered by evidence, each row a lesson, how often it happened, the file it would change and its state. A row opens to the evidence (run links and the exact check name, rule, question or feedback), a preview of the diff, and the buttons. A merged row shows its before and after.

## Lessons and suggestions

A **lesson** is a fact the engine already records, repeated enough to count. A **suggestion** is the one change to workspace files a lesson points at.
There are four kinds. Each has one trigger, one evidence source, one place it changes and one metric it is meant to move.

| Lesson | Trigger | Evidence | The pull request changes | The metric it should move |
| ------ | ------- | -------- | ------------------------ | ------------------------- |
| A check fails again | The same CI check name is `failing` in the `watch_ci` rows of 3 or more runs (2 or more distinct tickets) in 30 days, and no command in the target's `verify` list runs it | `watch_ci` `detail.checks`, `fix_attempts` | Add the command to `verify` in the layer's `targets.yaml`, and the line to the repo card's "Check before handing back". The command comes from the repo's CI workflow file, and a check whose command cannot be read there becomes a suggestion with the command left for the reviewer to type | CI fix attempts per run, and the share of runs where that check fails in CI |
| A guard denial repeats | The same rule denies in 3 or more runs in 30 days | `workspace_events` by rule, with the denied command text | Either add an allow entry for that command to `permissions.allow` in the layer's `settings.add.json`, or add a line to the repo card's "Never" section that says why the command is denied. The reviewer picks one of the two in the pull request, and the suggestion drafts the allow entry and the note together. It never edits `dangerous-patterns.txt` to remove a pattern | Denials of that rule per run, and `harness_error` failures that follow a denial |
| A question repeats | The same question, after lowercasing and collapsing whitespace, or two questions sharing 80 percent of their words, is asked in 3 or more runs on one target in 30 days | `answers` on the `plan` and `answer` rows, with the answers given | Add the answer as a note to the repo card, under a "Known answers" heading. The reviewer rewrites the note in their words | Questions asked per run on that target |
| A rework loop | A pipeline's runs are sent back (`reject_plan` or `request_changes`) in 30 percent or more of its ended runs over at least 5 runs in 30 days, and the typed feedback shares a theme | `gate_actions` for the count, `feedback` text for the theme | A change to the prompt or skill of the agent that step names: `.claude/agents/<agent>.md` or a skill's `SKILL.md`, or the layer's `AGENTS.append.md`. Drafted by a model run, then reviewed like any change (see "Who drafts it") | Send-backs per run, and first-pass success, for that pipeline |

The thresholds are settings (`SFCT_IMPROVE_MIN_RUNS`, default 3; `SFCT_IMPROVE_WINDOW_DAYS`, default the metrics retention) and round 2 question 3 asks whether the defaults are right.
A trigger counts runs, never rows, so one run that fails a check four times counts once.
A lesson names every run that counts, and each is a link to the run page, so a person can disagree with the lesson by reading its evidence.

### One lesson, one suggestion, one pull request

A lesson has a stable id built from its kind and its subject (`verify:<check name>`, `guard:<rule>`, `question:<normalised text hash>`, `rework:<pipeline>:<agent>`). The same lesson never makes a second pull request while one is open or after it merged.
A merged suggestion that the metric does not support (see "Did it help") can be proposed again only after another full window of new runs, so the list does not nag.

### Who drafts it

- The first three kinds are mechanical: the diff is a line in a file, built from the evidence by the wrapper with no model call.
- The rework kind needs prose. Its draft is one run of a small pipeline in the workspace, `improve-prompt`, with the shape the captain asked for: a `preflight` step first, then a `plan` that must list the validation steps it will run, then `implement`, then a validation step that runs exactly the plan's list, then `open_mr`. It uses a Haiku-class model by default and never Opus, as the project's standing direction for dispatched test runs asks. The pull request is the only output and its body carries the validation output; the run has no other gate because the pull request is the gate.
- Validation for a workspace change is the layer's own checks: `scripts/check-workspace-template.sh`, the guard's `test-guard.sh` and a fresh build with `build-workspace.sh` followed by `preflight.sh`. The plan names them, and a failed validation stops the run before any pull request is opened.
- The mechanical kinds run the same validation before the wrapper opens their pull request, so a suggestion that breaks the template check never reaches a person.
- A person can edit the draft on the pull request's branch before merging, as with any pull request.

### Where a pull request goes

- The default is the project layer (`workspaces/<layer>/`), because the evidence comes from runs on one target.
- A lesson goes to `workspace-template/` only when its evidence spans two or more targets, or when a person moves it there on the suggestion. With one target today every suggestion is a layer change.
- Where the layer lives is one setting per layer: a repository and a path. Today both are this repo. When project layers move to repositories of their own, that setting is the only thing the side changes.
- The branch is `workspace/<lesson id slug>` and the title follows the repo's convention with the context from `.github/title-contexts.txt`, for example `chore(workspace): [#N] add the web format check to the verify list`. The body starts with a marker line `sfct-suggestion: <lesson id>`, then the evidence with run links, and the metric to watch.

## Never applied silently

This is the rule the rest of the design keeps.

- A suggestion changes no file by itself. It opens a pull request, on its own for the mechanical kinds, and only the code host's merge changes the workspace.
- A suggestion cannot merge its own pull request, mark it ready, approve it or change a branch rule. The only write it makes to the code host is a branch, a commit on it and a pull request.
- The deployed copy changes only when a person builds it (`build-workspace.sh` at a run start), as today. A merged suggestion therefore reaches runs after the next build, and the Workspace page shows "behind by 1" until then.
- A suggestion cannot loosen the guard on its own. It may add an allow entry for a command a person reviews, and it never removes a denied pattern.
- The factory's own run records are read only. The side never edits a run, a metric or `run.json` to make a lesson look better.

## Did it help

When a suggestion's pull request merges, the side records the merge time and starts to measure.

- The **metric** is the one in the table's last column, computed by the metrics API for the lesson's subject only (for one check name, one rule, one question, one pipeline).
- **Before** is the last 10 ended runs on the target before the merge. **After** is the first 10 ended runs after the build that carried the merge. Runs between the merge and that build are in neither, because they still ran the old workspace. The build that carried it is the first `.deployed-from` whose commit contains the merge.
- The verdict needs 5 runs on each side. Fewer shows "too little data: 2 of 5 runs so far" and no verdict. The two numbers and the run counts are always shown beside the verdict.
- The verdict is **helped** when the rate fell by 30 percent or more, **worse** when it rose by 30 percent or more, and **no clear change** in between. The same bounds apply to every kind.
- The side says what a verdict cannot tell: runs differ in tickets, and 10 runs per side is a signal, not proof. A verdict is a label on two numbers, and the numbers stay visible.
- A **worse** or **no clear change** verdict opens no action by itself. It adds a "Revisit" button that opens the lesson again as a suggestion to revert or adjust, as one more pull request, for the person to decide.

## State and where it lives

| Data | Where | Why |
| ---- | ----- | --- |
| Workspace state (deployed commit, managed-file drift, last build, preflight) | Read on request from the runner, which holds the deployed copy | The wrapper does not mount the copy. One read-only runner endpoint, `GET /workspace`, answers `.deployed-from`, the build commit's time, the files in `sfct-managed` that differ from the build commit, and the tool inventory parsed from the files. |
| Preflight now | `POST /workspace/preflight` on the runner, a job with no model that runs `preflight.sh` | The Preflight button needs a fresh answer. The last preflight of a run is already a step row. |
| The repo's side of the comparison | One code host port read: the paths changed between two commits under the workspace paths | The side needs "behind by N" and the changed file list. `verify-sfct-ports` proves it on each backend. A backend that cannot answer shows "unknown", never "0". |
| Lessons and suggestion state | A second SQLite file on the wrapper's data volume, `workspace.db` | Dismissals and measured verdicts are state, and `metrics.db` is an index that can be deleted and rebuilt. |
| A suggestion's link to its pull request | The marker line in the pull request body, and `workspace.db` | The pull request is the record. A lost `workspace.db` is rebuilt from the code host by the marker, and dismissals are the one thing lost. |

The lessons are computed from the metrics API and the step rows by a job in the wrapper once an hour, and each lesson stores the run ids that counted.
The side reads them from two new endpoints behind the same webhook pattern as the metrics (`api-workspace.json`).

| Endpoint | Returns |
| -------- | ------- |
| `GET /workspace` | State, tool inventory, pipelines with steps, and use per pipeline from `/metrics/workspace` |
| `GET /suggestions?state=` | Lessons and suggestions with their evidence runs, state, pull request link and verdict |
| `POST /suggestions/{id}/open` | Opens the pull request, once. A second call returns the existing one |
| `POST /suggestions/{id}/dismiss` | Hides the lesson until another full window of new runs repeats it, with an optional reason that is kept |
| `POST /workspace/preflight` | Runs the preflight and returns its lines |

`/open` and `/dismiss` are writes behind the engine key like `act`, and are the only writes the side makes.

## How the side is built in the web app

- The web app gains two routes, `/workspace` and `/suggestions`, in a new `web/src/features/workspace/` folder, reading through `web/src/lib/api.ts` and `queries.ts` as the other features do. Numbers come from the metrics API and are never recomputed in the browser.
- The side uses the existing tokens and components (`Meter`, `StateBadge`, `StepTimeline`'s step chip). A pipeline chain reuses the step chip so steps look the same here and on the run page.
- The first cut needs no new dependency.

## Round 2 questions

The captain answered all five.

1. **Who opens the pull request?** Answered: the factory opens it on its own for the three mechanical kinds, and a person merges. The rework kind still waits for a person to press Open pull request. Two limits are mine, not the captain's: at most 3 suggestion pull requests are open at once, and a lesson whose pull request a person closed unmerged is dismissed until another full window of new runs repeats it. That keeps untested thresholds from filling the repo. `SFCT_IMPROVE_AUTO_OPEN` (default on) and `SFCT_IMPROVE_MAX_OPEN` (default 3) set them.
2. **How far may a guard suggestion go?** Answered, as recommended: it may propose an allow entry or a card note and never a pattern removal.
3. **Are the thresholds right?** Answered, as recommended: 3 runs in 30 days (2 tickets for checks); 30 percent send-back over 5 runs.
4. **Is the verdict rule enough?** Answered, as recommended: 10 runs a side, at least 5, a 30 percent move.
5. **May a model group the repeated questions and the feedback?** Answered: yes. The captain's words also describe how a model should present many decisions: make the small ones itself, keep them all for review, and show the top 5 or 10 first. That describes the interactive speccing session, a different part of the factory, and is carried to its own epic proposal. Here a Haiku-class call groups near-matching questions and feedback once an hour (`SFCT_IMPROVE_GROUP_WITH_MODEL`, default on), and each lesson shows the texts it grouped so a person can see the grouping.

## Build stories

Each is one pull request and works alone, in this order. Stories 1 and 2 need the metrics stories named; the rest need only the story before them.

1. **Record what lessons need.** Add the step `detail` (it holds `checks` and `fix_attempts`), `feedback` and `answers` to `run.json`, and a test that a mock run with a failing CI and a send-back writes them. This extends metrics story 1; if that story merges with these fields, this one is dropped. Proof: a mock-stack run's `run.json`.
2. **Workspace state endpoints.** The runner's `GET /workspace` and `POST /workspace/preflight`, the code host port's changed-paths read, and the wrapper's `GET /workspace` with the webhook. Proof: the endpoint answers on the mock stack for a built copy, shows "behind by 1" after a commit to `workspace-template/`, and `verify-sfct-ports` covers the port read.
3. **Workspace page.** The `/workspace` route: state row, tools, pipelines. Needs story 2 and the metrics workspace group (metrics story 6). Proof: `verify-sfct-web` screenshots on the mock stack.
4. **Lessons.** The hourly job and `workspace.db` for the three mechanical kinds, with `GET /suggestions`. Needs story 1, and metrics story 6 for the guard kind. Proof: unit tests with seeded run records that trip each trigger and each near miss.
5. **Suggestions page and pull requests.** The `/suggestions` route, the automatic open for the mechanical kinds with its cap of open pull requests, and `POST /suggestions/{id}/open` for the rest, which creates the branch, the commit and the pull request on a sandbox repo and refuses a second open. Proof: the mock code host holds the branch and the pull request with the marker, and a second call returns the same one.
6. **Before and after.** Merge detection, the build that carried it, the verdict and its display. Proof: a unit test of the windows and the verdict bounds, and a mock-stack run through merge, build and ten runs.
7. **The rework kind.** The `improve-prompt` pipeline (preflight, plan with its validation steps, implement, validate, open the pull request) and its lesson. Needs the pipeline's agent name to be read by steps and a validation step type (delivery pipeline pieces, not filed here); until then the kind stays off and the side says so. Proof: a seeded send-back history yields one pull request whose diff touches only the named agent file.

## Risks

- Three of the four lessons wait on fields that `run.json` does not hold today (story 1). Until it merges they have no evidence, and the page says "waiting for run data", never "no lessons".
- With one target and a few runs a week, thresholds of 3 runs in 30 days will fire rarely at first. That is by design: a wrong suggestion costs a person a review.
- A guard allow entry widens what a run may do. It goes through a pull request and a person reads the command, and the "never removes a pattern" rule keeps the worst case to one more permitted command.
- The before and after is a comparison of two small groups of runs. The side shows both numbers and counts and does not claim cause.

## References

- [direction.md](direction.md): the self-improvement side and the epic.
- [metrics.md](metrics.md): the endpoints and stories this design reads.
- [sdlc/artifacts.md](sdlc/artifacts.md): the run artifacts.
- [workspaces/software-factory/README.md](../../workspaces/software-factory/README.md): the layer a suggestion changes today, and the build.
- [workspace-template/README.md](../../workspace-template/README.md): the template.
