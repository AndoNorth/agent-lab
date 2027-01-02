# The board

## Sub-features

- Five columns, Ready, Running, Waiting on you, Review and Done, each with a count of its cards.
- A card shows the issue key and title, the state badge, the current step, cost, tokens against the budget and the time in column, counted from the current step's start (`step_started_at` on `GET /webhook/runs`).
- A run moves between columns by its state: a retrying step is Running, a gate is Waiting on you, the merge request gate is Review, an ended run is Done.
- The Board item in the header counts the runs that wait on a person and shows nothing at zero.
- Done keeps ended runs of the last 7 days, with a 24 hour and a 30 day choice.
- A card opens its run page.
- A card shows only the actions of its state (`cardActionsFor` in `web/src/lib/actions.ts`). Start opens a panel with a budget preset that has no default, the earlier-run mark and second-start warning, and a link to the Start page. An approval opens a peek with the gate panel's content and a pre-focused Approve; Send back, Reject and Request changes open the run page's feedback dialog; Answer opens the run page at the question; Pause, Resume, Restart and Extend budget use the run page's calls; Cancel asks once.
- A refused action (409) shows `actionError`'s message on the card and the list refreshes.

- A strip of four tiles across the top, each linking to `/resources`: runs in flight (split into running, waiting on you and in review), first-pass success, the factory's CPU and memory share and the Claude share. The two share tiles say the host has not reported while the sampler is offline, and the flow tiles stay.
- `/resources`, reached from the Resources item in the header: a window selector (1 hour to 90 days), the flow tiles with cost per merged PR, and the waits-at-gates bars.

## How to get to it (user POV)

Open Board from the navigation.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the tests "The board actions: ..." (Start panel, plan peek, approve, 409, Cancel) and "The board: a run on HOOK-102 moves through Running, Waiting on you, Review and Done", with a screenshot of each column state.
A model outage (`failUntilCleared("llm", "503")`) holds the run in its plan step, so the Running card stays long enough to read.
The run list's `step_started_at` is compared with the started_at of the current step row of `GET /webhook/run`.
The test "The flow strip and /resources" compares the strip, the page's flow tiles, cost per merged PR and gate bars with `GET /webhook/metrics` (`group=flow`, `summary`, `cost`) and reads the share tiles while the sampler is offline. The 30 day window must hold a gate wait and a merged run, so the journey fails on an empty stack: run it after the other journeys, or start the copy with `session.sh --seed` (`scripts/seed-runs.sh`) first.
chrome-devtools-axi: `drive.sh` opens the board and reads the columns.

## Gotchas

- A run moves on the board or on the run page, and the board follows on its next poll (5 seconds).
- The 409 is made by approving behind an open peek through `actOnRun`; a card's own refusal text is kept on the page after the card moves column.
- The run list shows runs of the whole copy, so the journey cancels open runs first and finds its own card by ticket key.
