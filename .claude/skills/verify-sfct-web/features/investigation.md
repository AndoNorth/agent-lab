# A run that investigates first

## Sub-features

- A run on the `investigate-first` pipeline stops at "Waiting for your approval of the investigation", before any plan.
- The panel shows the stored findings as markdown: headings, lists and code render, raw html does not, images are dropped, and links open in a new tab only when they are http or https.
- A size selector starts on the size the session proposed, and a change is sent with Approve or Send back.
- Send back opens the feedback dialog and reruns the investigation as a new version, and the panel says how many times the findings can still be sent back (three).
  After the last one only Approve is offered.
- An Artifacts list on the run page shows each stored artifact with a link to every version.
- Approving continues to the plan gate.

## How to get to it (user POV)

Start a run on the `investigate-first` pipeline.
The Start page does not offer a pipeline yet, so start it through `POST /webhook/runs` with `"pipeline": "investigate-first"`.
The run page is `/runs/<id>`.

## Driving it with Playwright

Playwright: the test "A run that investigates first", with a step for the gate, one for sending the findings back, and one for approving.
It starts the run through the API, then drives the page and compares the gate, the artifact version and the step rows with `GET /webhook/run`.
chrome-devtools-axi has no journey for it yet.

## Gotchas

- The mock stack runs the `fake` harness, so the findings are a canned reply that names the pinned commit and proposes size `small`.
- A run on this pipeline holds its ticket like any other run, and the journey cancels it at the end through `cancelOpenRuns`.
