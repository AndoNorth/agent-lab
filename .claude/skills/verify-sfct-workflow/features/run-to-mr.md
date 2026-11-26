# A run from ticket to merge request

## Sub-features

- Start: a ticket and a budget start a run through `POST /webhook/runs`.
- Plan: the model call, the plan shown, and the approval gate with approve, reject with a reason, and re-plan.
- Clarifying questions: a vague ticket stops at AWAITING_ANSWER, survives a worker restart, plans with the answers, and a model that keeps asking is stopped by the round cap.
- Implement: Claude Code in the runner with the canned `fake` edit, a pushed branch, and the tool-call trace.
- Merge request: a pull request on the mock GitHub, the review gate with approve and change request, and the tracker status and comment.
- Cancel at any gate, a flaky merge request step that retries, a run that fails with its step and message, and its restart (see [restart-from-failed-step.md](restart-from-failed-step.md)).
- Run sync: the Tracker and MR check agrees with the run at the end.

## How to get to it (user POV)

The owner runs `./scripts/check-ticket-agent.sh` by hand, or uses the web app: pick a ticket, a budget, approve the plan, approve the merge request.
The web skill drives the same journey through the browser.

## Driving it with the script driver

`run.sh workflow script` calls `check-ticket-agent.sh` with the environment of the copy (`AIATM_N8N_URL`, `AIATM_MOCK_ADMIN_DIRECT_URL`, the integration key from the copy's env file).
It resets the mock tracker to its seeds and switches the mock LLM to its fixed-reply mode, and puts the mode back when it ends.
Each phase prints `ok` or `FAIL` with the value it expected.

## Gotchas

- It starts more runs than the default hourly cap of 5, so the copy runs with `AIATM_RATE_CAP_PER_HOUR=50`.
  `launch.sh` sets it, and a stack that was brought up by hand with the default fails this check at once.
- Takes about 2 minutes.
- No model is called: the replies are canned, so this proves the plumbing, not the quality of a plan.
