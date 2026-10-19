# A read-only tracker (JIRA)

## Sub-features

- Home lists only the tickets that carry the `aiatm-sandbox` label, and the ticket without it is not offered.
- A run on a JIRA ticket reaches the plan gate and the merge request gate like any other, and ends Completed.
- The run page marks the tracker as read-only: the strip "Tracker and MR" says "The tracker is read-only: the agent does not write to the ticket, and a person moves it.", the Ticket row says "read-only" and never "in sync", "out of sync" or "expected", and there is no Reapply status button.
- The strip lists each skipped tracker write under "Skipped tracker writes", the same count as `skipped` in `GET /webhook/run`.
- The Comment step is shown as Skipped with its reason, not as Failed and not as a warning.
- The result links the merge request and holds no comment id.
- At 390px the pages stay inside the window.

## How to get to it (user POV)

Start the stack with `AIATM_TRACKER_BACKEND=jira`, open Home, pick a ticket, start a run and approve both gates.
In the mock profile `acli` is a fake over the mock JIRA, so this needs no account and no login.

## Driving it with Playwright and chrome-devtools-axi

The drivers pick the journey from `GET /webhook/profile`.
On the JIRA tracker they run this one and skip the mock tracker journeys, which use ticket ids and failure injection that only the mock tracker has.

```bash
S=.claude/skills/verify-aiatm-shared/scripts
$S/run.sh web both -- --tracker jira
```

Playwright: the test "A read-only tracker", with screenshots `jira-home`, `jira-plan-gate`, `jira-completed` and `jira-narrow-run-page`.
chrome-devtools-axi: the first block of `drive.sh`, with the same screenshots.
Both compare the page with `GET /webhook/run` (`ticket.read_only`, `skipped`, the Comment step, `result.comment_id`).

## Gotchas

- Switching the tracker recreates the stack's Temporal volume, so `launch.sh` refuses while a run is open: both drivers cancel open runs first.
- Run `run.sh web both` afterwards (no arguments) to put the copy back on the mock tracker.
