# Home run state

## Sub-features

- Each home row says one state: Ready, Running with its step ("Implement, step 4 of 7"), Waiting on you with its gate, Paused, Budget exceeded or Failed.
- A ticket with an open run is listed under Open runs, cannot be selected, and its Open run link opens that run.
- The Runs tab shows how many runs are open.
- The run page shows the breadcrumb Start > Runs > ticket key, and both links work.
- A start refused with `ticket_busy` links to the existing run.

## How to get to it (user POV)

Start a run on a ticket, then open the home page again.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the step "Home shows the open run on its ticket, and the breadcrumb leads back".
The open-run count on the tab is compared with the non-terminal runs of `GET /webhook/runs`.

## Gotchas

- The count is the number of runs that are not COMPLETED or CANCELLED, so a FAILED run counts until it is cancelled.
  Runs left by an earlier domain count too, so the check reads the API rather than assuming 1.
- The 390px home screenshot (`narrow-home-open-run`) is the one to look at for the narrow rows.
