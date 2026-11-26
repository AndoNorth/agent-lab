# A failed run: Restart and Cancel

## Sub-features

- A failed run's page shows the badge Failed, the line "The run failed at <step>." with the message, and a panel "Restart or cancel the run".
- Restart is the focused default, and Cancel sits beside it.
  The header's "Cancel run" button is not shown, so there is one Cancel.
- Restart runs the failed step again: the run leaves FAILED, the error line goes, and the run reaches its next gate or completes.
- Cancel ends the run at once with no confirmation, and the page shows Cancelled with no Restart.
- The Runs count badge in the main nav (aria-label like "1 open") follows the action at once: it still reads "1 open" right after Restart, and is gone right after Cancel, with no wait for the list's 5 second poll.
- The page keeps polling a failed run, so a restart from another tab shows up.

## How to get to it (user POV)

Start a run and let a step fail, for example with the Dev drawer's failure injection on the code host.
The run page is `/runs/<id>`.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the test "A failed run waits for Restart or Cancel", with the steps for the failure, the ticket held, Restart and Cancel.
It sets a codehost `503 until_cleared` rule through `/webhook/dev/failures` before approving the plan, waits up to three minutes for the panel, reads the Runs count badge right after Restart and Cancel, and reads `GET /webhook/run` to compare the failed step, the step rows and the final state.
chrome-devtools-axi: the last part of `drive.sh`, with `failed-run` and `after-restart` screenshots, and the Runs count read right after Restart.

## Gotchas

- The outage has to outlast five attempts of Open MR, so the page needs about a minute to reach FAILED.
- The rule must be cleared before Restart, or the step fails again.
- Both drivers cancel failed runs at the start, because a failed run is open and holds its ticket.
