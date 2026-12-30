---
status: deferred
date: 2026-12-30
updated: 2026-12-30
issues: [182]
scope: [web, workspace, metrics, wrapper, runner, code-host]
---

# Self-improvement side: the AI workspace in view, lessons from runs, and suggestions as workspace pull requests

> **Deferred.** The captain chose to build metrics first: metrics that show the loops (rework, CI fixes, question rounds) and the tools (agents, skills, guard, scripts) of one project's AI workspace, so the workspace and the project's factory operations can be upgraded from evidence. This design stays as the target those metrics lead to. Its build stories are filed but wait, and nothing here is built until the captain asks.

Part of the Factory UX epic (#182), serving the self-improvement side of [direction.md](direction.md).
It reads the numbers that [metrics.md](metrics.md) defines, and it is the other side of the split web app from the operations side.

## Problem

The AI workspace decides how every run behaves: which agents exist, what the command guard allows, which checks a run should do before it hands back, what each repo card tells the agent.
Today nobody can see it from the web app, and nothing connects what runs keep hitting to the files that would stop them hitting it.

- A person has to open `workspace-template/` and `workspaces/agent-lab/` in an editor to learn what tools a run has.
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
| Run target and `verify` list | `workspaces/agent-lab/targets.yaml` | The commands a run should execute before it hands back. The engine records the list and does not run it yet. |
| Prompt packs | None as workspace files | The plan and investigation prompts are Python modules in the runner (`plan_prompt.py`, `investigate_prompt.py`). The toolset epic is where they would move into the workspace. |
| The deployed copy | A folder outside the repo, built by `build-workspace.sh` | `.deployed-from` holds the 40-character commit the build used. `.git/sfct-managed` lists the files the build owns. The build commits only those, with the message `build: workspace-template and <layer> layer at <12 characters>`. Metrics story 10 replaces `.deployed-from` with a committed `.workspace-build.json` holding the layer, the commit and the tool inventory. |
| Preflight | The `preflight` step | A runner job with no model. Its step row's `last_error` carries the `FAIL` lines when it fails (metrics story 1 records that field in `run.json`). |

What the runs record that a lesson can use (details in [metrics.md](metrics.md)):

- A `watch_ci` row's `detail` holds `checks`, a list of `{name, state, summary}` from the code host, and `fix_attempts`. The workflow reads the names of the failing checks from it to tell the agent what to fix. `run.json` does not keep `detail` today.
- A typed send-back (`reject_plan` or `request_changes`) is stored as `feedback` on the next `plan`, `investigate` or `implement` row, not on the gate row, and there it sits beside the engine's own text, such as `CI failed on ...` after a failing CI. The `{question, answer}` pairs are `answers` on the next `plan` or `implement` row, never on an `answer` row. `run.json` keeps neither today, and its `gate_actions` entry holds only `action`, `by` and `at`. Metrics story 11 writes each row's `feedback` and `answers` into `run.json`, which delivers this design's story 1. A send-back's typed text is the `feedback` of the row whose loop kind is a send-back (the row after a gate that sent the work back), so a rework theme groups only what a person typed and leaves out the engine's CI text. A spec revision's feedback also lists the spec check's problems after the typed text.
- `gate_actions` in `run.json` holds each action with its time, so the send-backs (`reject_plan`, `request_changes`) are countable now.
- Guard denials are not stored anywhere. Metrics stories 12 and 13 count them by rule in `tool_use`, and metrics story 6 keeps example texts, the first three per rule from each job, as `workspace_events`.

So the check lesson waits on step `detail` (metrics story 1, #189), the question and rework lessons wait on this design's story 1, which metrics story 11 delivers, and the guard lesson waits on metrics story 13 for its counts and metrics story 6 for the denied command text; the build stories below say which.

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
| A check fails again | A GitHub check is `failing` in the `watch_ci` rows of 3 or more runs (2 or more distinct tickets) in 30 days, and the commands of the job behind it are not all in the target's `verify` list. Waiting for CI is off unless `SFCT_CI_WAIT_S` is above zero, so the kind needs it turned on and the page says so when it is off | `watch_ci` `detail.checks`, `fix_attempts` | Add the job's missing commands to `verify` in the layer's `targets.yaml`, and the lines to the repo card's "Check before handing back". The commands come from the job in the repo's CI workflow file. A command the layer's guard patterns deny, such as the mock-stack job's `./scripts/stack.sh mock up`, is never proposed: that check shows as a lesson with no suggestion, and its row says why. Every Python and web CI command is in this target's `verify` list already, so on this repo the kind fires only for jobs that need more than those | CI fix attempts per run, and the share of runs where that check fails in CI |
| A guard denial repeats | The same denial repeats in 3 or more runs in 30 days, keyed by its rule, or by its command when no rule matched | Refusal counts by rule from `tool_use` (metrics story 13), and `workspace_events` (metrics story 6) for the denied command text and its source | Split by source. A denial from a hook pattern (`dangerous-patterns.txt` or `local-patterns.txt`) or from a `permissions.deny` entry gets only a line in the repo card's "Never" section saying why the command is denied: `deny-dangerous.sh` is a PreToolUse hook that exits 2, which blocks the call whatever `permissions.allow` says, and a deny entry beats an allow entry, so an allow entry would change nothing. A refusal of a command no allow entry matched (a headless run in `dontAsk` or `acceptEdits` mode) gets either an allow entry in the layer's `settings.add.json` or the card note, and the reviewer picks one. The suggestion never edits a pattern file to remove a pattern | Denials of that rule or command per run, and `harness_error` failures that follow a denial |
| A question repeats | The same question, after lowercasing and collapsing whitespace, or a group of near-matching questions that an hourly Haiku-class call forms (round 2 question 5), is asked in 3 or more runs on one target in 30 days | `answers` on the `plan` and `implement` rows, with the answers given | Add the answer as a note to the repo card, under a "Known answers" heading. The reviewer rewrites the note in their words | Questions asked per run on that target |
| A rework loop | A pipeline's runs are sent back (`reject_plan` or `request_changes`) in 30 percent or more of its ended runs over at least 5 runs in 30 days, and the typed feedback shares a theme, which the same hourly model call finds (`SFCT_IMPROVE_GROUP_WITH_MODEL`; word overlap applies only when it is off) | `gate_actions` for the count, and the `feedback` of the send-back rows (metrics story 11) for the theme | A prompt or skill change in `workspace-template/`: `.claude/agents/<agent>.md` or a skill's `SKILL.md`, so every deployment gets it. A rule only this layer needs goes to the layer's `AGENTS.append.md`. The layer never gets a copy of a template agent or skill file, because a file with the same path replaces the template's and later template improvements would stop reaching the layer. Drafted by a model run, then reviewed like any change (see "Who drafts it") | Send-backs per run, and first-pass success, for that pipeline |

The thresholds are settings: `SFCT_IMPROVE_MIN_RUNS` (default 3), `SFCT_IMPROVE_MIN_TICKETS` (2, for checks), `SFCT_IMPROVE_SENDBACK_RATE` (0.3), `SFCT_IMPROVE_SENDBACK_MIN_RUNS` (5) and `SFCT_IMPROVE_WINDOW_DAYS` (default the metrics retention). Round 2 question 3 asked whether the defaults are right, and they change without a rebuild.
A trigger counts runs, never rows, so one run that fails a check four times counts once.
A lesson names every run that counts, and each is a link to the run page, so a person can disagree with the lesson by reading its evidence.

### One lesson, one suggestion, one pull request

A lesson has a stable id built from its kind, its target and its subject (`verify:<target>:<check name>`, `guard:<target>:<rule or command>`, `question:<target>:<hash of the group's first question>`, `rework:<target>:<pipeline>:<agent>`). A group of near-matching questions keeps the hash of the first question that formed it, so later matches join it. The side opens no second pull request for a lesson on its own while one is open or after one merged, with two exceptions: after another full window of new runs when the verdict did not support the merged suggestion, and when a person presses Revisit.
A pull request a person closed unmerged also holds the lesson back until another full window of new runs repeats it, so the list does not nag. Every repeat rule is in this section.

### Who drafts it

- The first three kinds are mechanical: the diff is a line in a file, built from the evidence by the wrapper with no model call. Only the grouping of near-matching questions, once an hour, uses a model.
- The rework kind needs prose. Its draft is one run of a small pipeline in the workspace, `improve-prompt`, with the shape the captain asked for: a `preflight` step first, then a `plan` that must list the validation steps it will run, then `implement`, then a validation step that runs exactly the plan's list, then `open_mr`. The run starts only when a person presses Open pull request on the suggestion, and the row shows no diff until then, so rework lessons spend no model tokens on their own. It starts with no ticket, so story 7 gives the engine a run that begins from a lesson instead of `fetch_ticket`. A short prose edit needs only a small model and costs little, so it uses a Haiku-class model by default and never Opus. The pull request is the only output and its body carries the validation output; the run has no other gate because the pull request is the gate.
- Validation for a workspace change is the layer's own checks: `scripts/check-workspace-template.sh`, the guard's `test-guard.sh` and a fresh build with `build-workspace.sh` followed by `preflight.sh`. The plan names them, and a failed validation stops the run before any pull request is opened.
- The mechanical kinds follow a small decision rule before their automatic pull request. Running the checks locally is the default: a runner job with no model runs them through the `hc` harness on the lab host before the suggestion branch is pushed, and a failing check opens nothing. Neither the wrapper's image nor the runner's has `jq`, node, `vp` or docker, so "locally" means a host that has them: the lab host, and on the mock stack the opt-in stand-in host. The rule relies on CI's workspace job instead when the harness cannot reach such a host (the `hc` harness is absent or offline). The suggestion then opens with its pull request's check state shown on its row, and a person sees a red check before merging. `SFCT_IMPROVE_PRECHECK` (default `local`, or `ci`) forces one side. The `improve-prompt` validate step is unchanged.
- A person can edit the draft on the pull request's branch before merging, as with any pull request.

### Where a pull request goes

- The default is the project layer (`workspaces/<layer>/`), because the evidence comes from runs on one target. A layer in another repository follows that repository's title rule.
- A lesson goes to `workspace-template/` only when its evidence spans two or more targets, or when a person moves it there on the suggestion. With one target today every suggestion is a layer change.
- Where the layer lives is one setting per layer: a repository and a path. Today both are this repo. When project layers move to repositories of their own, that setting is the only thing the side changes.
- The branch is `chore/workspace-<lesson slug>`, following the repo's `<type>/<slug>` rule, and the title follows the repo's convention with the context from `.github/title-contexts.txt`: `chore(workspace): [no-issue] add the web format check to the verify list`. The side files no issue, so the bracket is `[no-issue]`. The body starts with a marker line `sfct-suggestion: <lesson id>`, then the evidence with run links, and the metric to watch.
- How the pull request is made: the wrapper holds no git token and the code host port has no branch or commit operation. A runner job with no model, which already holds the push token and pushes run branches, pushes the suggestion branch with its one commit, and the existing `open_mr` operation opens the pull request. No new write operation lands on the four backends.

## Never applied silently

This is the rule the rest of the design keeps.

- A suggestion changes no file by itself. It opens a pull request, on its own for the mechanical kinds, and only the code host's merge changes the workspace.
- A suggestion cannot merge its own pull request, mark it ready, approve it or change a branch rule. The only writes it makes to the code host are a branch and a commit pushed by the runner, and a pull request opened through `open_mr`.
- The deployed copy changes only when it is built (`build-workspace.sh`), never by a suggestion. A merged suggestion therefore reaches runs after the next build, and the Workspace page shows "behind by 1" until then. Today a person runs `build-workspace.sh`; once the copy is built at each run start (open pull request #201), the build that carries a merge is the next run start.
- A suggestion cannot loosen the guard. It may add an allow entry for a command that a person reviews, only for a refusal no rule matched, and it never removes a denied pattern or a deny entry.
- The factory's own run records are read only. The side never edits a run, a metric or `run.json` to make a lesson look better.

## Did it help

When a suggestion's pull request merges, the side records the merge time and starts to measure.

- The **metric** is the one in the table's last column, computed by the metrics API for the lesson's subject only (for one check name, one rule, one question, one pipeline).
- **Before** is the last 10 ended runs on the target before the merge, and the side stores that number and its run ids in `workspace.db` when it detects the merge, because the 30-day metrics window will have dropped them by the time 10 later runs exist. **After** is the first 10 ended runs that started after the build that carried the merge, so a run that started earlier on the old workspace, even if it ended later, is in neither side. The build's time is read from the deployed copy's own build commits, which `GET /workspace` already reads, and the build that carried the merge is the first whose source commit in `.workspace-build.json` (metrics story 10) contains it.
- The verdict needs 5 runs on each side. Fewer shows "too little data: 2 of 5 runs so far" and no verdict. The two numbers and the run counts are always shown beside the verdict.
- The verdict is **helped** when the rate fell by 30 percent or more, **worse** when it rose by 30 percent or more, and **no clear change** in between. The same bounds apply to every kind.
- The side says what a verdict cannot tell: runs differ in tickets, and 10 runs per side is a signal, not proof. A verdict is a label on two numbers, and the numbers stay visible.
- A **worse** or **no clear change** verdict opens no action by itself. It adds a "Revisit" button that opens the lesson again as a suggestion to revert or adjust, as one more pull request, for the person to decide.

## State and where it lives

| Data | Where | Why |
| ---- | ----- | --- |
| Workspace state (deployed commit, managed-file drift, last build, preflight) | Read by the wrapper from the deployed copy through the read-only workspace mount it already has for `pipelines/`, widened to the whole copy | The runner holds no copy: it reaches the lab host's copy only through the `hc` harness, and other harnesses, including the mock stack's fake one, have none. The wrapper's read works on the mock stack, so the side is tried there without a live model. `GET /workspace` answers the source commit from `.workspace-build.json` (metrics story 10), the build commit's time, the files in `sfct-managed` that differ from the build commit, and the tool inventory parsed from the files. |
| Preflight now | `POST /workspace/preflight` on the runner, a job with no model that runs `preflight.sh` | The Preflight button needs a fresh answer. The last preflight of a run is already a step row. Without the `hc` harness the job answers skipped, as the `preflight` step does today. |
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

`/open` and `/dismiss` are writes behind the engine key like `act`. They and the hourly job's automatic pull requests for the mechanical kinds are the only writes the side makes.

## How the side is built in the web app

- The web app gains two routes, `/workspace` and `/suggestions`, in a new `web/src/features/workspace/` folder, reading through `web/src/lib/api.ts` and `queries.ts` as the other features do. Numbers come from the metrics API and are never recomputed in the browser.
- The side uses the existing tokens and components (`Meter`, `StateBadge`, `StepTimeline`'s step chip). A pipeline chain reuses the step chip so steps look the same here and on the run page.
- The first cut needs no new dependency.

## Round 2 questions

The captain answered all five.

1. **Who opens the pull request?** Answered: the factory opens it on its own for the three mechanical kinds, and a person merges. The rework kind still waits for a person to press Open pull request. This design adds two limits the captain did not ask for: at most 3 suggestion pull requests are open at once, and a lesson whose pull request a person closed unmerged is dismissed until another full window of new runs repeats it. That keeps untested thresholds from filling the repo. `SFCT_IMPROVE_AUTO_OPEN` (default on) and `SFCT_IMPROVE_MAX_OPEN` (default 3) set them.
2. **How far may a guard suggestion go?** Answered, as recommended: it may propose a card note for any repeated denial, an allow entry only for a refusal no rule matched, and never a pattern removal. The answer was given before the review found that an allow entry cannot lift a hook-pattern or deny-entry denial, so the page keeps the answer's limit and applies that split.
3. **Are the thresholds right?** Answered, as recommended: 3 runs in 30 days (2 tickets for checks); 30 percent send-back over 5 runs.
4. **Is the verdict rule enough?** Answered, as recommended: 10 runs a side, at least 5, a 30 percent move.
5. **May a model group the repeated questions and the feedback?** Answered: yes. The captain's words also describe how a model should present many decisions: make the small ones itself, keep them all for review, and show the top 5 or 10 first. That describes the interactive speccing session, a different part of the factory, and is carried to its own epic proposal. Here a Haiku-class call groups near-matching questions and feedback once an hour (`SFCT_IMPROVE_GROUP_WITH_MODEL`, default on), and each lesson shows the texts it grouped so a person can see the grouping.

## Build stories

Each is one pull request. Dependencies are named per story; a story with none can start at once.

1. **Record what lessons need.** Metrics story 11 delivers it: each step row's `feedback` and `answers` in `run.json`, read as above (step `detail` is metrics story 1, #189). This story closes as covered when metrics story 11 ships. Proof: metrics story 11's workflow test with a send-back and a question.
2. **Workspace state.** Widen the wrapper's read-only workspace mount from `pipelines/` to the whole copy, add the code host port's changed-paths read, the wrapper's `GET /workspace` with its webhook, and the runner's `POST /workspace/preflight` (skipped without `hc`). Needs the wrapper data volume from metrics story 2, and metrics story 10 for the `.workspace-build.json` it reads. Proof: on the isolated mock stack with `SFCT_WORKSPACE_DIR` pointing at a built copy, the endpoint answers and shows "behind by 1" after a commit to `workspace-template/`; `verify-sfct-ports` covers the port read.
3. **Workspace page.** The `/workspace` route: state row, tools, pipelines. Needs story 2, metrics story 6 for `/metrics/workspace` and metrics story 13 for the refusal counts in the use column. Proof: `verify-sfct-web` screenshots on the mock stack with a built copy.
4. **Lessons.** The hourly job and `workspace.db` for the three mechanical kinds, with `GET /suggestions`, and the hourly Haiku-class call that groups near-matching questions (`SFCT_IMPROVE_GROUP_WITH_MODEL`, default on). Needs metrics story 2 (the data volume and the metrics API); the check kind needs metrics story 1 (#189) and `SFCT_CI_WAIT_S` above zero; the question kind needs story 1, which metrics story 11 delivers; the guard kind needs metrics story 13 for its counts by rule and metrics story 6 for the denied command text and its source. Proof: unit tests with seeded run records that trip each trigger and each near miss, including a check whose commands are all in `verify` and a denied command that gets no suggestion.
5. **Suggestions page and pull requests.** The `/suggestions` route, the automatic open for the mechanical kinds with its cap of open pull requests, and `POST /suggestions/{id}/open` for the rest. A runner job with no model pushes the branch and the existing `open_mr` opens the pull request. Needs story 4. Proof: the mock code host holds the branch and the pull request with the marker, a second call returns the same one, a failing local check opens nothing, and a suggestion sent to CI because no host can run the checks opens with its check state on its row.
6. **Before and after.** Merge detection, the build that carried it, the verdict and its display, with the Before number stored at merge. Needs story 5, and metrics story 10 for the build's source commit. Proof: a unit test of the windows and the verdict bounds, including a run that started before the build and ended after it, and a mock-stack run through merge, build and ten runs.
7. **The rework kind.** The `improve-prompt` pipeline (preflight, plan with its validation steps, implement, validate, open the pull request) started from a lesson with no ticket, and its lesson. Needs story 5, steps that read their agent name and a validation step type (delivery pipeline pieces, not filed here); until then the kind stays off and the side says so. Proof: a seeded send-back history yields one pull request whose diff touches only a file under `workspace-template/` or the layer's `AGENTS.append.md`.

## Risks

- The check lesson needs CI waiting turned on and the question and rework lessons need story 1. Until the field they need exists, the page says "waiting for run data", never "no lessons".
- With one target and a few runs a week, thresholds of 3 runs in 30 days will fire rarely at first. That is by design: a wrong suggestion costs a person a review.
- A guard allow entry widens what a run may do. It goes through a pull request and a person reads the command, it applies only to refusals no rule matched, and the "never removes a pattern" rule keeps the worst case to one more permitted command.
- The before and after is a comparison of two small groups of runs. The side shows both numbers and counts and does not claim cause.

## References

- [direction.md](direction.md): the self-improvement side and the epic.
- [metrics.md](metrics.md): the endpoints and stories this design reads.
- [sdlc/artifacts.md](sdlc/artifacts.md): the run artifacts.
- [workspaces/agent-lab/README.md](../../workspaces/agent-lab/README.md): the layer a suggestion changes today, and the build.
- [workspace-template/README.md](../../workspace-template/README.md): the template.
