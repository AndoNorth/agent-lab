# A read-only tracker (JIRA)

## Sub-features

- Home lists only the To Do tickets that carry the `aiatm-sandbox` label, in one section per team, and the ticket without the label and the Done, Rejected and In Progress ones are not offered.
- A run on a JIRA ticket reaches the plan gate and the merge request gate like any other, and ends Completed.
- The run page marks the tracker as read-only: the strip "Tracker and MR" says "The tracker is read-only: the agent does not write to the ticket, and a person moves it.", the Ticket row says "read-only" and never "in sync", "out of sync" or "expected", and there is no Reapply status button.
- The strip lists each skipped tracker write under "Skipped tracker writes", the same count as `skipped` in `GET /webhook/run`.
- The Comment step is shown as Skipped with its reason, not as Failed and not as a warning.
- The result links the merge request and holds no comment id.
- With a scope file (`status_map`, team `groups`), Home shows one section per team and each ticket's JIRA status as its badge ("To Do") instead of "Ready".
- A run page on such a tracker says "Next in the tracker: move <key> to <JIRA status>." in the strip, from the `wanted` of the skipped status writes.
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

### A team-grouped board from a snapshot

A snapshot of a real board replays with no login: put a scope file and the cache file in a directory and start the stack with
`AIATM_JIRA_CONFIG_DIR=<dir> AIATM_JIRA_CONFIG_FILE=scope.yaml AIATM_JIRA_CACHE_FILE=cache.json AIATM_JIRA_SOURCE=cache AIATM_JIRA_DEMO_NO_LABEL=1 AIATM_JIRA_BASE_JQL=<the base_jql of the file>`
through `launch.sh --web --tracker jira`.
The environment's `AIATM_JIRA_BASE_JQL` outranks the file, and the mock profile sets one that the snapshot does not match, so set it to the file's.
Check that `GET /webhook/tickets` has `team` and `tracker_status` on each ticket, that the page's sections equal the teams in it, and compare the badges with the board.
Keep the snapshot and its screenshots out of git: they hold real ticket titles.

## Gotchas

- Switching the tracker recreates the stack's Temporal volume, so `launch.sh` refuses while a run is open: both drivers cancel open runs first.
- Run `run.sh web both` afterwards (no arguments) to put the copy back on the mock tracker.
