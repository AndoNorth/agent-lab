# The board

## Sub-features

- Five columns, Ready, Running, Waiting on you, Review and Done, each with a count of its cards.
- A card shows the issue key and title, the state badge, the current step, cost, tokens against the budget and the time in column, counted from the current step's start (`step_started_at` on `GET /webhook/runs`).
- A run moves between columns by its state: a retrying step is Running, a gate is Waiting on you, the merge request gate is Review, an ended run is Done.
- The Board item in the header counts the runs that wait on a person and shows nothing at zero.
- Done keeps ended runs of the last 7 days, with a 24 hour and a 30 day choice.
- A card opens its run page.

## How to get to it (user POV)

Open Board from the navigation.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the test "The board: a run on HOOK-102 moves through Running, Waiting on you, Review and Done", with a screenshot of each column state.
A model outage (`failUntilCleared("llm", "503")`) holds the run in its plan step, so the Running card stays long enough to read.
The run list's `step_started_at` is compared with the started_at of the current step row of `GET /webhook/run`.
chrome-devtools-axi: `drive.sh` opens the board and reads the columns.

## Gotchas

- The board is read-only: the run moves on the run page, and the board follows on its next poll (5 seconds).
- The run list shows runs of the whole copy, so the journey cancels open runs first and finds its own card by ticket key.
