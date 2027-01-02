# The run page and its two gates

## Sub-features

- The plan gate: the plan the page shows equals `plan_md` from the API.
- Reject with a reason (the "Too vague" chip), after which the run plans again.
- Approve the plan: the run moves to the merge request gate.
- The merge request gate: the files changed on the page equal the API's.
- Approve the merge request: the run ends COMPLETED, and the result links the pull request.
- Step state and spend shown while the run goes.
- The header totals: `Agent worked` (every step except the gates and answers) and `Waited on a person` (approve plan, review MR, answer).
- The breakdown panel under the timeline: time, token and cost bars by step, naming the largest step of each; the time bar's waiting part (hatched) equals the header's `Waited on a person`.
- The resource peak under the bars: with no sample it shows nothing; with the real host sampler reporting to the copy and a process working in the run's folder, it shows the CPU and memory peak and the method, equal to the run-metrics answer (issue #293).

## How to get to it (user POV)

Start a run from the home page.
The run page is `/runs/<id>`.
At the plan gate press Approve or Reject, at the merge request gate press Approve.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the steps "Reject asks for a reason...", "Approve moves the run to the merge request gate...", "Approve the merge request completes the run".
Each step waits on the visible gate, acts through the page's own buttons, then reads `GET /webhook/runs/<id>` and compares.
chrome-devtools-axi: `drive.sh` follows the same order with `axi_click`, `axi_wait_run_state` and `axi_check_match`.
The final API state is saved as `data/run-final.json`.

## Gotchas

- The mock planner gives a fixed plan, so the page text is stable.
  Compare the page with the API, not with a literal string.
- A run left open by an earlier run blocks nothing, but both drivers cancel it first so the list is predictable.
- A rejected plan counts a second plan call against the budget: the 100k preset leaves room, a small preset may stop at "Budget exceeded" (the guardrails skill covers that).
