---
status: implemented
date: 2026-10-10
updated: 2026-11-28
issues: []
scope: [web]
---

# Factory UI: user story

Frame of reference for what the user does and sees in the SPA.
It records the decisions locked in the design session, plus the behaviour added later by the spec review.
Where this file differs from the spec (`docs/superpowers/specs/2026-10-10-ticket-to-mr-agent-poc-design.md`), the spec wins.
The source page is `.lavish/ui-user-story.html` in the main checkout (untracked scratch).
Visual design is in `docs/system-design/ui-theme.md`.

## Who and why

- Primary user: a developer-operator (the author, a colleague, or a client in a demo).
  When a ticket lands, they want an agent to plan and implement it, but only under their approval and inside a budget, so they hand off the grind without losing control or getting a surprise bill.
- Secondary: the demo audience.
  They watch the same screen and need to see, without explanation, that the agent can be paused, rejected, retried and resumed later.
- The Dev drawer is for the operator playing "chaos monkey".
  It makes the guardrails visible on demand and is not part of the product story.

## Decisions

| Id | Decision |
|---|---|
| Q1 | Start requires choosing a budget preset (25k, 50k, 100k tokens). There is no default, so Start stays disabled until one is chosen. |
| Q2 | Polling plus a manual Refresh button. No push. |
| Q3 | Reject and Request changes take free text plus quick-pick chips (too vague, wrong scope, missing tests). |
| Q4 | Many runs can be active at once, limited only by the hourly rate cap. |
| Q5 | Rework spends from budget. There is a budget per phase plus a total, so usage spreads across a long session while tasks keep moving. |
| Q6 | The phase split is fixed and baked into each preset. |
| Rule | Human-in-the-loop prompts ship with defaults so one click moves the run on. Approve is the primary, pre-focused action. Extend budget is pre-filled with the preset size. A chip fills the Reject feedback box. Only a custom reason or custom amount needs typing. |

Presets and their split: 25k is 5k Plan and 20k Implement, 50k is 10k and 40k, 100k is 20k and 80k.

## Happy path: HOOK-102

1. Open the app. The Start screen shows the seeded tickets grouped by area (HOOK, BILL, AUTH, BUG).
2. Pick HOOK-102 and a budget preset. See the total cap, its Plan and Implement split, and "runs this hour: n of cap".
3. Press Start. The run detail page opens with Fetch ticket in progress.
4. Watch it plan. Fetch ticket completes with a duration, Plan goes live, and the tokens meter climbs. The page updates by polling, and Refresh forces it.
5. The run stops at "Awaiting plan approval". The panel shows the plan, with Approve as the pre-focused primary button and Reject beside it. One click on Approve moves on.
6. Implement runs against its phase allowance. The meter shows tokens used and running cost.
7. Open MR completes. The panel shows the MR link, title and a change summary.
8. The run stops at "Awaiting MR review". Press Approve.
9. Comment on ticket completes, and the comment text and MR link are shown.
10. The run shows Completed with total time, tokens, cost and retry count. It appears in the Run list with a green badge and its spend.

## Alternate and exception stories

### A. Plan rejected with feedback (BUG-404, deliberately vague)

- The plan arrives at the plan gate and is vague.
- Press Reject, tap the "too vague" chip (it fills the feedback box), and add detail.
- The timeline shows Plan again as a new iteration, with the feedback quoted. Spend from the first attempt stays on the meter.
- A better plan arrives. Approve it and the run continues as the happy path.

### B. Budget exceeded, then extend (BILL-201 or AUTH-301, large)

- The run stops at "Budget exceeded" and says which phase tripped.
- The panel shows phase and total usage against the caps, and offers Extend budget (amount pre-filled with the preset size, editable) or Cancel.
- Re-plans and requested MR changes spend from their phase allowance.
- Accept the default or change the amount. The run resumes at the same step, not from the start.
- If the extension is too small for the next call, the run stops at "Budget exceeded" again.
- Cancel ends the run as Cancelled with spend kept.

### C. Transient error with visible retries (HOOK-103, GitLab 500 on the first MR attempt)

- Open MR hits a 500. The step shows "Retrying, attempt 2 of N, next try in 4s", and the retry log shows the last error and delay.
- The run is not failed and no action is needed. The next attempt succeeds and the step row shows "1 retry".
- The same pattern applies to a JIRA 503 and an agent timeout, triggered on demand from the Dev drawer.

### D. Non-retryable failure (fail fast)

- A step hits an error that retrying cannot fix (bad ticket key, auth rejected) or exhausts its retries.
- The run goes straight to Failed, with the failing step marked red, the error in plain words, and the retry log.
- The user starts a new run from the same ticket.

### E. Pause and resume

- While a step is running, press Pause. The panel shows "Pausing" until the step finishes.
- The run then shows Paused and no new step starts. Spend stops growing once the in-flight call returns.
- Press Resume later and it continues at the step it was on.

### F. Cancel

- At any time, including while waiting for approval or during retries, press Cancel and confirm.
- The run ends as Cancelled at once. Completed steps and spend remain visible. A cancelled run cannot be resumed.

### G. Rate cap hit when starting

- After the hourly cap is used, pressing Start creates no run.
- A clear message shows how many runs are used and when the next slot opens, and the ticket and budget selections are kept.

### H. Come back later to a run waiting for approval (durability)

- Close the tab at "Awaiting plan approval", even restart the worker or the stack.
- Reopen the app, find the run in the Run list with an "Awaiting approval" badge, and open it. The same plan and the Approve and Reject buttons are there.
- Nothing was lost or re-spent.

### I. MR review asks for changes

- At "Awaiting MR review", press Request changes and type what is wrong (chips help).
- The run goes back to Implement with the feedback, then to Open MR and review again. The same MR gets a new commit.

## Added by the spec review

These stories were not in the original design session.
They come from the spec's guardrails and are defined in the spec.

### J. LLM rate limit pauses every run

- The LLM provider says "too many requests" (or the tokens left in its window are too low for the next call).
- Each active run pauses at its next LLM call and shows Paused with the reason "rate limit" and a countdown to `resume_after`.
- Resume is locked until the countdown ends. A banner on every screen says the LLM limit is reached.
- New starts are refused with the same message while the limit is active.
- After the countdown, press Resume. The run repeats the LLM step, and pauses again if the limit is still active.

### K. The worker is offline

- With the worker stopped, pages still load.
- A "Worker offline, runs are safe" banner shows, run rows and views show an Offline badge and an unknown spend, and no actions are offered.
- A start returns an error and creates no run.
- When the worker restarts, runs continue where they were.

## Run states and available actions

Retrying is not a state.
It shows on the current step while the backoff runs.

| State | What the user sees | Actions |
|---|---|---|
| Running (fetch, plan, implement, open MR, comment) | Step live, tokens climbing, attempt number on a re-plan, "Pausing" when a pause was requested | Pause, Cancel |
| Awaiting plan approval | The plan, confidence, spend so far | Approve (default), Reject with chips and free text, Cancel |
| Awaiting MR review | MR link, change summary, spend | Approve (default), Request changes with chips and free text, Cancel |
| Budget exceeded | Phase and total usage against the caps, which phase tripped | Extend budget (pre-filled), Cancel |
| Paused (user) | Frozen step, spend frozen, "paused at" step | Resume, Cancel |
| Paused (rate limit) | Same, plus a countdown to `resume_after` | Resume (locked until the countdown ends), Cancel |
| Completed | Totals for time, tokens, cost and retries, MR and comment links | Start a new run from the same ticket |
| Failed | Failing step in red, plain-language error, retry log | Start a new run from the same ticket |
| Cancelled | Steps done so far and their spend | Start a new run from the same ticket |
| Offline (worker not reachable) | Last known data and a banner | none |

Always on every active run: live meters (tokens against the budget, cost, runs this hour against the cap) and the retry log.

## Where the original design session differs from the spec

- The session story mentions a cost cap and showed free "Max tokens" and "Max cost" inputs on the Start screen.
  The spec enforces tokens only through presets, and cost is a display value.
- The session story said the panel shows "which limit tripped: the phase allowance or the total".
  The spec sets the total to the sum of the phase allowances, so the phase is what trips.
- The session story did not cover the LLM rate-limit pause or the offline state (stories J and K).
