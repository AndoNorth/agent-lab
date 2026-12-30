# Control

## Sub-features

- Pause at a step boundary, resume, and cancel from PAUSED.
- Retries: an injected tracker outage shows as a retry on the run, a cancel during the retries ends the run, and an outage that outlasts every attempt ends FAILED with the step and the message.
- Dev reset: refuses while a run is going, and goes ahead with force.
- Worker offline: a start is a `503 worker_unavailable` and creates no run, an existing run reads degraded, the run list and the rate endpoint degrade instead of hanging, and an action is a 503.
- After the worker is back, the run is readable again as it was left.

## How to get to it (user POV)

On a run page press Pause and Resume.
The Dev drawer injects an outage and resets the data.
To see the worker offline, stop the worker container by hand.

## Driving it with the script driver

`check-guardrails.sh` injects failures through the mock service's admin API and stops and starts the worker container of this copy with docker.
The worker section waits up to two minutes for its last poll to age out, and is the longest part: `--skip-offline` leaves it out.

## Gotchas

- The offline section stops only the worker container of the copy, and the check starts it again on exit however it ends.
  If the process is killed outright the worker can stay stopped: `docker ps -a` shows it as exited, and `docker start <its container>` brings it back.
- A run left in the middle of a retry by an interrupted check is cancelled by the next one, which cancels every open run first.
- A FAILED run waits for a restart and holds its ticket, and Dev reset does not end it.
  The retries section cancels the run its outage failed, so the dev reset and worker offline sections can start their own runs on that ticket.
