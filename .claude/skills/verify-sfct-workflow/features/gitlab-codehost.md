# The mixed run on a GitLab code host

## Sub-features

- The profile reports tracker `github` and code host `gitlab`.
- The run opens one merge request on GitLab for its branch, with the plan and the changed files, and the link in the run result is the merge request's `web_url`.
- A change request adds a commit to the same branch and updates the one rework note in place, found again by its marker, so GitLab holds one merge request and one note.
- The tracker still gets its status and comment (GitHub), and the comment carries the merge request link.
- Run sync reads the merge request back: state `open` while the run waits, and `ci` from the pipeline's status (success is passing, failed or canceled is failing, running or pending is pending, none is no `ci`).
- The shared failure paths hold on this code host: a flaky first merge request call is retried, and an outage fails the run at Open MR and restarts from that step.

## How to get to it (user POV)

Set `SFCT_CODEHOST_BACKEND=gitlab` and bring the stack up: `SFCT_CODEHOST_BACKEND=gitlab ./scripts/stack.sh mock up`, then `SFCT_CODEHOST_BACKEND=gitlab ./scripts/check-ticket-agent.sh`.
The live profile also needs `GITLAB_PROJECT` and a token, see `docs/guides/dev-env-setup.md`.

## Driving it with the script driver

`run.sh workflow script -- --codehost gitlab` launches the copy with the GitLab code host and runs `check-ticket-agent.sh` with the backends the copy runs.
The GitLab block of that script reads the mock GitLab directly for the merge requests and notes, and sets the pipeline status through `POST /_admin/gitlab/merge-request`, because the mock has no CI of its own.
The web skill shows the same strip in a browser (`run.sh web both -- --codehost gitlab`).

## Gotchas

- The mock GitLab keeps one project, `mock/sandbox`, and `/_admin/reset` clears its merge requests and notes.
- The second check (file tracker and local code host) is skipped with this flag, because it would switch the copy's backends away from GitLab.
