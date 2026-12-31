# A run that shapes first

## Sub-features

- A run on the `shaped` pipeline stops at "Waiting for your decisions, round N of 3", before any plan.
- One card per open decision: the title, why it matters, the options as radios with their trade-offs, a Recommended badge, and a box for the person's own words.
  The recommendation is preselected, so Send answers with no changes keeps every recommendation.
- A decision that carries a picture shows it in a frame under its why.
  The frame has an empty `sandbox` and a CSP of `default-src 'none'`, so the agent written HTML runs no script and loads nothing.
- The draft spec is shown as sanitised markdown beside the cards, and below them on a narrow screen.
  At the spec gate a section that is new or different from the previous version carries a Changed mark.
- Answering moves the run to "Waiting for your approval of the spec", which offers Approve spec and Send back.
  After three revisions only Approve spec is offered, and the panel says how many decisions are still open when the rounds ran out.
- A spec whose `factory` block names a domain or need the workspace does not declare shows the problems and cannot be approved, only sent back.
  Other runs in flight in the same domains are listed as a warning, and approval is still allowed.
- Under the cards and at the spec gate, "All decisions (N)" opens the full list, filtered by who settles each (Asked, Agent calls, Facts), with the answer and who gave it.
  From version 2 on, a compare shows what a version added, removed, changed and reopened against an earlier one.
- At the spec gate each closed ask or agent decision has Reopen, which asks it again in a new decisions round; the card shows "reopened 1x".
- A run on the superpowers spec template shows the spec as its sections (intent, goals, approaches, design) and a Your calls list with the approaches decision first, in place of the marked draft. It holds no plan: Approve spec goes straight on to implement and the merge request review.
- A spec with figures shows each beside the cards and at the spec gate, as an image fitted to the window. A press switches it to actual size and the next press back, a drag pans it at actual size, and it runs no script. "Write a note on this figure" selects it, and its words go with the round's answers; "Redraw figures only" sends the notes without answering a decision. The shaper redraws the figure, the engine exports it again and the card carries a Redrawn mark. Each figure's `.drawio` and `.drawio.svg` download. Playwright test "A figure in the spec" drives it, and chrome-devtools-axi has no journey for it yet.
- Approving the spec makes it the plan: the run goes on to implement and stops at the merge request review, with no plan step.

## How to get to it (user POV)

Start a run on the `shaped` pipeline.
The Start page does not offer a pipeline yet, so start it through `POST /webhook/runs` with `"pipeline": "shaped"`.
The run page is `/runs/<id>`.

## Driving it with Playwright

Playwright: the test "A run that shapes first", with a step for the decisions gate (desktop and narrow screenshots), one for answering, one for the decision list and compare, one for Reopen, and one for approving the spec.
chrome-devtools-axi has no journey for it yet.

## Gotchas

- The mock stack runs the `fake` harness with the `fake` figure exporter (`SFCT_DRAWIO_EXPORT`, set by `env.sh`), which draws the cell labels as text, so a figure here shows its labels and no layout; the real export is checked on its own. Its canned shaper draws one figure, `flow`, and redraws it with the person's note as one more label.
- The mock stack runs the `fake` harness, so the decisions are a canned pair (d1, d2), d1 with a small client and server picture, and the spec is a canned draft.
- A run on this pipeline holds its ticket like any other run, and the journey cancels it at the end through `cancelOpenRuns`.
