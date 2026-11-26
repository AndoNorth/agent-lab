# The Tracker and MR strip on a GitLab merge request

## Sub-features

- The "Tracker and MR" card has a "Merge request" row: the state as a link to the merge request, then `checks <passing|failing|pending>` when the code host reports a pipeline, then "in sync".
- With no pipeline the row shows the state only, with no checks text.
- A GitLab pipeline status maps to the word: running or pending is pending, success is passing, failed or canceled is failing.
- "Check now" reads the code host again, so a changed pipeline shows without a reload.
- The link on the gate and in the result is the merge request's GitLab URL.

## How to get to it (user POV)

Start a run on a stack whose code host is GitLab, approve the plan, and open the run page at the merge request gate.
The card sits under the agent activity.
Press Check now after the pipeline changes.

## Driving it with Playwright and chrome-devtools-axi

Playwright: the test "The Tracker and MR strip shows the GitLab merge request's state and its checks", skipped unless `GET /webhook/profile` reports `codehost: gitlab`.
chrome-devtools-axi: the last part of `drive.sh`, with `gitlab-strip-*` screenshots.
Both set the pipeline through `POST /_admin/gitlab/merge-request` on the mock service, click Check now, and compare the row with `GET /webhook/run-sync`.
Run them with `run.sh web both -- --codehost gitlab`.

## Gotchas

- The mock GitLab has no CI of its own, so the pipeline is a status the check sets.
- A stack on the GitHub code host skips this journey and says why.
