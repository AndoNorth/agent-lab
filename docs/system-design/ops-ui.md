---
status: draft
date: 2026-12-30
updated: 2026-12-30
issues: [182]
scope: [web, metrics]
---

# Operations side: the board, the resources and flow view, and where a run's time went

Part of the Factory UX epic (#182), serving the operations side of [direction.md](direction.md).
It reads the numbers [metrics.md](metrics.md) defines and the API that page settles.

## Round 2 questions

The captain answered all six on the round 2 card; recommendations and answers are below.

1. **Where do paused runs sit on the board?**
   Answered: in Waiting on you, with a Resume action. The captain chose it on the card's premise that the inference limit resumes a run alone. That premise was false: every pause, the inference limit's included, waits for a person's Resume (`python/ticket_agent/workflows.py`), which makes the choice stronger, so the page keeps it. The alternative kept a paused run in Running.
2. **How does an approval work from a card?**
   Answered (a): the card opens a peek with what is being approved and a pre-focused Approve, as in "The actions on a card". The alternative was a one-click Approve on the card, which is the fastest and lets a person approve a plan or a merge request unread.
3. **How does Start work from a card?**
   Answered (a): a panel with the budget preset, which has no default as the Start page's rule says, and a link to the Start page for the other options (target, model, pipeline, Claude access). The Start page stays the one place for those options. The alternative opened the Start page with the issue chosen.
4. **How long does Done keep runs?**
   Answered (a): 7 days, with a filter for 24 hours and 30 days. The card said the Runs page keeps all runs. It does not: the run list holds the 50 newest runs plus up to 50 more running ones, so on a busy engine Done loses runs past that cap, and the 30 day filter shows only what the list holds.
5. **Where do the resources go?**
   Answered (a): a tile strip on the board and the full view at `/resources`. The alternative was the page only.
6. **Which build stories are filed?**
   Answered (b): all five, with stories 4 and 5 marked as waiting on their metrics stories. The stories are filed now, as the captain asked, and are written with the two decisions above.

## Decisions after review

Two findings of the review needed a call, and the captain made both.

1. **A card's time in column.** `updated_at` in the run list is the run's start time for every open run (`python/ticket_agent/service.py`), so it cannot give a wait. Decided: the engine adds the current step row's `started_at` to the run list's summary, and a card counts its time in column from it. A gate step starts when its wait begins, so for the six gate states, the five in Waiting on you and the merge request review in Review, it is the wait so far. For a paused, failed or budget-stopped run the last row is the step that stopped, or the last finished step, so the number also counts that step's own run, and a Running card's number restarts at each step. This is a small engine change inside story 1.
2. **The run page panel.** The run page already shows waiting against working in its header and each step's time in its timeline and Usage table. Decided: a new panel with time, token and cost bars, as designed in "The run page: where time and tokens went". It adds the share of each step and the largest one, which the page does not show.

## Problem

The web app is about to have two sides: an operations side, which this page designs, and a self-improvement side, which has its own page.
The operations side today is a Start page, a run list and a run page.
They answer "what does this one ticket or run need", and nothing answers the questions a person asks first.

- What needs me right now? The run list sorts by start time and shows a badge, so a plan waiting for approval sits among finished runs.
- What is the factory doing and how much of the computer and the Claude allowance is it using?
- Where did a run's time and tokens go? The run page already shows a table of tokens, cost and time per step, the agent's working time against the wait on a person, and each gate's duration, but it never names the step that took the most.

## Goals

- Keep the Start page, the run list and the run page.
- Add a board of issues and runs in five stages: Ready, Running, Waiting on you, Review and Done, with the actions a person takes from a card.
- Add a resources and flow view: runs in flight, waits at gates, CPU, memory and the factory's share of both, and Claude usage with the factory's share.
- Show on the run page where a run's time and tokens went.
- Build stories that deliver this in small steps, each proved with `verify-sfct-web`.

## Non-Goals

- Sign-in, people and who acted. The web app stays open, as the captain asked, and a card shows no assignee. Who acted is the later shared-use epic. The run's `owner` is a typed label today and stays one.
- The self-improvement side: workspace tools, pipelines and suggestions have their own design page.
- Changing the pipeline, the gates or the run states. The board only reads them.
- Alerts, budgets that stop a run, and drag-and-drop to move a card. The engine decides when a run moves, and a drag would pretend a person can.

## What exists today

| Part | What it does | Where |
| ---- | ------------ | ----- |
| Start page | Lists the tracker's issues, groups them, and starts a run with a budget preset and the run target options | `web/src/features/start/StartPage.tsx` |
| Run list | The 50 newest runs plus up to 50 more running ones, with state badge, current step, tokens and start time, and filters | `web/src/features/runs/RunListPage.tsx` |
| Run page | The step timeline with each step's duration, the panel for the gate the run waits at, the usage table with per-step time and cost, and the working and waiting time split in its header | `web/src/features/run/RunPage.tsx` |
| Gate actions | One function per state says which actions a person may take there | `web/src/lib/actions.ts` |
| Run summary | `GET /webhook/runs` gives per run the state, current step, tokens, cost, start and last update | `RunSummary` in `web/src/lib/types.ts` |
| Run view | `GET /webhook/run?id=` gives the step rows with `started_at`, `duration_ms`, `tokens` and `cost_usd` | `RunView` in `web/src/lib/types.ts` |
| Rate banner | The worker-offline and inference-limit banners show on every page | `web/src/App.tsx` |

Two facts the design leans on.
The run list already carries what a card needs (state, step, cost, start), so the board's first build needs no new API.
The step rows already carry time, tokens and cost for a live run, so the run page's breakdown needs the metrics API only for the parts that a step row does not hold: gate waits of an ended run, resource peaks and the ledger total.

## The shape of the app

The header gains a switch between the two sides, and the operations side gains two pages.

| Side | Pages | Route |
| ---- | ----- | ----- |
| Operations | Start (unchanged), Board (new), Runs (unchanged), Resources (new) | `/`, `/board`, `/runs`, `/resources` |
| Workspace | Designed on its own page | Reserved, not built here |
| Both | A run's page | `/runs/:id` |

The Start page stays the home page.
The board is where a person goes to see and act, and the Start page is where a person picks an issue and its start options.
The header's existing banners and the Dev drawer stay as they are.

## The board

One card per issue with an open run, one card per issue with no open run in the Ready column, and one card per run that ended in the last 7 days in Done.
An issue with open runs is shown once, as `buildHomeRows` in `web/src/lib/homeRows.ts` already decides: the newest open run speaks for its issue.
Done holds one card per ended run, so an issue whose run ended also sits in Ready, and can have several Done cards.

### Which run state is in which column

Waiting on you means the factory needs a person's decision to go on.
A paused run needs a person too, because every pause, the inference limit's included, waits for a Resume, so it is in Waiting on you with a Resume action.

| Column | Run states | Cards in it |
| ------ | ---------- | ----------- |
| Ready | no open run | Tracker issues with no open run |
| Running | `RUNNING`, `UNKNOWN` | The agent works, a retry is under way, or the worker is offline and the run cannot be read |
| Waiting on you | `AWAITING_ANSWER`, `AWAITING_DECISIONS`, `AWAITING_INVESTIGATION_APPROVAL`, `AWAITING_SPEC_APPROVAL`, `AWAITING_PLAN_APPROVAL`, `BUDGET_EXCEEDED`, `FAILED`, `PAUSED` | A question, a decision, an approval before code is written, a budget stop, a pause that waits for Resume, or a failure that waits for Restart or Cancel |
| Review | `AWAITING_MR_REVIEW` | The merge request is open and its checks have run |
| Done | `COMPLETED`, `CANCELLED` | Ended runs of the last 7 days, with the outcome as the badge |

### What a card shows

- The issue key and title, the state badge the app already draws, and the current step.
- Cost so far and tokens against the budget, from the run summary.
- How long the card has been in its column. Counted from the current step's `started_at`, which story 1 adds to the run summary, because `updated_at` is the start time of every open run today. It is the wait so far only for the six gate states (the five in Waiting on you and the merge request review); for a paused, failed or budget-stopped run it also counts the step that stopped, and for a Running card it is the time in the current step.
- The action buttons of the next section. The card opens the run page when pressed anywhere else.

A Waiting on you card is drawn with the warning colour of the badge, so the column reads at a glance.
The column header counts its cards, as the Runs nav item counts open runs today.

### The actions on a card

The board uses the actions of `web/src/lib/actions.ts` and adds none to the engine.
A card shows the actions that apply to its state and nothing else.
If the engine answers 409 because the run moved, the card shows the message `actionError` gives and refreshes.

| State | Actions on the card | Opens |
| ----- | ------------------- | ----- |
| none (Ready) | Start | A panel with the budget preset, which has no default, the Start page's marks for an issue with an earlier run (run before, cache only) and its warning before a second start, and a link to the Start page for the other start options |
| `RUNNING` | `pause`, `cancel` | Cancel asks once |
| `PAUSED` | `resume`, `cancel` | |
| `UNKNOWN` | none | The run page, because the engine refuses every action while the worker is offline |
| `AWAITING_ANSWER` | Answer | The run page at the question, because an answer is a form |
| `AWAITING_DECISIONS` | Answer | The run page at the decisions, for the same reason |
| `AWAITING_INVESTIGATION_APPROVAL` | `approve_investigation`, `request_changes` | A peek with the investigation, then the action |
| `AWAITING_SPEC_APPROVAL` | `approve_spec`, `request_changes`, `reopen_decisions` | A peek with the spec's open points and problems, then the action |
| `AWAITING_PLAN_APPROVAL` | `approve_plan`, `reject_plan` | A peek with the plan, then the action |
| `BUDGET_EXCEEDED` | `extend_budget`, `cancel` | The amount, filled with the preset size as the run page does |
| `FAILED` | `restart`, `cancel` | |
| `AWAITING_MR_REVIEW` | `approve_mr`, `request_changes` | A peek with the merge request summary and files changed, then the action |
| `COMPLETED`, `CANCELLED` | none | The run page |

An approval opens a peek, a side panel with the same content as the run page's gate panel and the pre-focused Approve button, and never approves with one click on the card.
The person who approves sees what they approve, and the action is the same call the run page makes.
Send back, Reject and Request changes open the feedback dialog the run page already uses.

The web app has no sign-in, so any person who can open it can act on any card.
That is what it does today on the run page, and the board does not widen it.

### What the board does not do

There is no drag between columns.
The columns follow the engine's state, so a card moves when the run does, and a drag would offer a move the engine would refuse.
The board polls as the run list does, and the Refresh button forces it.

## The resources and flow view

A page at `/resources` and a strip across the top of the board, both reading [the metrics API](metrics.md#the-api-both-sides-read).
The order follows the captain's choice in the metrics round 2: flow and cost first, then resources.

| Block | Shows | Metric and endpoint |
| ----- | ----- | ------------------- |
| Flow tiles | Runs in flight, split into running, waiting on you and in review, with the same states as the board's columns; first-pass success; cost per merged PR | Flow and cost groups, `GET /metrics/summary` |
| Waits at gates | The median and 90th percentile wait per gate over the window, as bars, so the slow approval stands out | `GET /metrics/flow` |
| Host and factory CPU and memory | Two series on one time axis: the whole computer and the factory's share of it, with the method the sampler used | `GET /metrics/resources?by=run` |
| Per run | The runs in flight with each one's CPU and memory now, so a heavy run is found | `GET /metrics/resources?by=run` |
| Claude usage | The factory's tokens and cost in the window and, when the sampler can read the host's Claude Code logs, its share of all Claude Code tokens on that host | `GET /metrics/summary`, `GET /metrics/cost` |

The window selector offers the five windows the API accepts: 1 hour, 24 hours, 7 days, 30 days and 90 days.
The strip on the board has four tiles and links to the page: runs in flight, first-pass success, the factory's share of CPU and memory, and the Claude share. Cost per merged PR is on the page only. This page owns the strip's contents, and [metrics.md](metrics.md) points here.

Each number follows the metrics API's rules, so a gap is a gap:

- A value marked `partial` shows a note and is never drawn as zero.
- `sampler: "offline"` replaces the resource blocks with one line saying the host has not reported, and the flow and cost blocks stay.
- The Claude share shows the factory's usage alone while the share is `partial`, as the metrics design says.

## The run page: where time and tokens went

A new panel on the run page, under the timeline and above the usage table, answers "where did it go".
It has three rows, each a bar split by step.

| Row | The bar is split by | Why |
| --- | ------------------- | --- |
| Time | Step, with the steps that wait on a person drawn apart from the steps the agent worked | One run's time is mostly waiting more often than working, and the page should say so |
| Tokens | Step, input and output tokens together | The largest step is the one to trim |
| Cost | Step | Tokens of a cheap model and a dear one are not the same |

The panel names the step that took the most of each row and its share, such as "Plan took 41% of the tokens".
For a run that has resource data it adds the peak CPU and memory of the run's scopes.

Where each number comes from.
For a live run, and for any run whose workflow is still readable, the step rows hold time, tokens and cost, so the panel needs no new API.
For an ended run whose workflow is gone, and for the resource peak and the ledger total of any run, it reads `GET /runs/{run_id}/metrics`, whose fields the metrics design settles.
The panel adds the run's peak CPU and memory with the sampling methods when `resource_peak` is present, and nothing when it is null or marked `partial`. A value the API marks `partial` is shown as missing, and a run with no timing yet shows no panel, as the working and waiting split behaves today.

## Build stories

Each is one pull request, works alone and is proved on the isolated mock stack with `verify-sfct-web` ([run and evidence](../../.claude/skills/verify-sfct-web/SKILL.md)).
They are listed in build order.
The mock stack seeds issues, not finished runs, so the proofs that show a populated board use the seed story of the metrics design (its story 7) or start runs by the verifier's own journey, as `verify-sfct-web` does today.

1. **Board, read-only.**
   `web/src/lib/board.ts` maps an issue list and a run list to the five columns with the table above, the `/board` route, a Board item in the header and a count on it. Cards show key, title, badge, step, cost and time in column. The engine adds `step_started_at`, the current step row's `started_at`, to each run in `GET /webhook/runs` and to `RunSummary` in `web/src/lib/types.ts`.
   Proof: a Python test that the run list carries `step_started_at` for an open run, and a unit test that names every `RunState` and its column. `verify-sfct-web`: start a run on `HOOK-102`, its card is in Running, then in Waiting on you at the plan gate, then in Review, then in Done, with a screenshot of each.
2. **Card actions.**
   Start with the budget preset, the approval peeks, Answer links to the run page, Pause, Resume, Cancel, Extend budget and Restart, all through `web/src/lib/actions.ts` and the existing API calls.
   Proof: `verify-sfct-web`: approve the plan from the board and see the same run state the API reports. A stale card is refused with the 409 message. Cancel from the board shows the run as Cancelled in Done.
3. **Run page: where time and tokens went.**
   The panel of the section above, from the step rows. The gate waits of an ended run whose workflow is gone, and the resource peak, are added when the metrics API serves `GET /runs/{run_id}/metrics`.
   Proof: a finished mock run's panel names its largest step, and the time bar's waiting part equals the run page's existing working and waiting split. Waits on none to start, on metrics story 2 for an ended run whose workflow is gone, and on metrics stories 3 and 4 for the resource peak.
4. **Flow strip and waits at gates.**
   The flow tiles on the board and the waits-at-gates bars on `/resources`.
   Proof: after a mock run, the tiles match `GET /webhook/metrics?group=flow`. Waits on metrics story 2.
5. **Resources view.**
   `/resources` with the host and factory series, per-run rows, Claude usage and the share, and the offline and partial states.
   Proof: a sampled run's scope shows under its run id, and with the sampler stopped the page says the host has not reported. Waits on metrics stories 3 and 4.

Story 1 adds one field to the run list, and stories 2 and 3 need no new engine work. Stories 1 to 3 can start at once.
Stories 4 and 5 are blocked by the metrics stories named in each.
Metrics story 7 (seed runs) serves the proofs of all five.

## Risks

- A card's time in column counts from the current step's start, so a long working step shows its own length, not a wait. Gate waits of ended runs are exact only in the metrics API, and the Waits at gates bars are the record.
- A one-click path past the peek would let a plan be approved unread. The design keeps the peek, and question 2 lets the captain choose otherwise.
- The board and the run list show the same runs, so a person can wonder which to use. The board is for acting and the run list is for filtering, and both read the same capped list. The header names them for that.
- The board polls the run list, which reads each run's workflow. A large number of open runs makes that read slow, and the shared use epic revisits it.

## References

- [direction.md](direction.md): the operations side and the epic.
- [metrics.md](metrics.md): the metric groups, the dispatch tags and the API this page reads.
- [ui-user-story.md](ui-user-story.md) and [ui-theme.md](ui-theme.md): what the current pages do and the colour and layout rules the new pages follow.
- [epic-delivery.md](../guides/epic-delivery.md): how a design page becomes issues.
