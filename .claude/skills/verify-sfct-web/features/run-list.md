# The run list

## Sub-features

- A row for each run, with its ticket, state badge and spend.
- Filters by state: the filter finds the finished run and hides it under another state.
- The final badge for a COMPLETED run.
- A narrow layout: at 390px wide the pages do not scroll sideways.

## How to get to it (user POV)

Open Runs from the navigation.
Choose a state filter.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the steps "The run list shows the run, and its filter finds it" and "A narrow window keeps the pages inside the window".
The list is compared with `GET /webhook/runs`, and the window check reads `document.documentElement.scrollWidth` against the viewport.
chrome-devtools-axi: `drive.sh` opens the list, reads the row for its run, and clicks the filter.

## Gotchas

- The list shows runs of the whole copy, so a run left by an earlier domain is listed too.
  The drivers look up their own run by id.
- Take the 390px screenshot for the PR: the overflow check passes on a page that is clipped but not scrollable, so look.
