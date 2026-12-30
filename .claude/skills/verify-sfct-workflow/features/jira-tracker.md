# The JIRA tracker (read-only)

## Sub-features

- The Start page lists only the tickets that carry the sandbox label (`aiatm-sandbox`), and marks them read-only.
- A run through both gates with the JIRA tracker and the GitHub code host ends COMPLETED.
- The tracker writes are recorded as skipped, never as a failure and never retried: the Comment step is `skipped`, `skipped` lists the status and comment writes, and there is no warning and no error.
- The run view marks the ticket read-only from the first step, and the Tracker and MR check (`GET /webhook/run-sync`) reports the tracker as read-only and in sync.
- The result carries the pull request link and no comment id.
- A ticket without the label cannot be run: the run fails at Fetch ticket with the label rule in the message.
- The mock JIRA holds the same tickets, byte for byte, after the runs: nothing was written.
- The runs the check started are cancelled when it ends, so a failed check leaves no open run behind.

## How to get to it (user POV)

`SFCT_TRACKER_BACKEND=jira ./scripts/stack.sh mock up`, then `./scripts/check-jira-tracker.sh`.
In the mock profile the `jira-tracker` service runs a fake `acli` over the mock JIRA, so no account, login or network is involved.
`run.sh workflow` does the switch and the check.

## Driving it with the script driver

`verify.sh` calls `launch.sh --tracker jira --codehost github`, which restarts the copy on the JIRA tracker, then `check-jira-tracker.sh`.
The web side of the same run is in the web skill: [../../verify-sfct-web/features/read-only-tracker.md](../../verify-sfct-web/features/read-only-tracker.md).

## Gotchas

- Switching backends recreates the Temporal volume, and `stack.sh` refuses while a run is open: the check cancels its two runs when it ends, whatever the result, and no other run.
- Never point this at a real JIRA: the live run is the owner's step and needs the owner's `acli` login (a snapshot replay, `source: cache`, shows a real board with no login).
