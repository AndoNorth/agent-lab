# Restart from the failed step

## Sub-features

Not built yet: tracked in issue #34 ("Feat: Restart a failed run from its failed step").
Today a run that ends FAILED stays FAILED, and `check-ticket-agent.sh` proves only that it fails with the step and the message.

## How to get to it (user POV)

There is no restart control yet.
The owner starts a new run for the ticket.

## Driving it with the harness

When #34 lands, add its checks to `check-ticket-agent.sh` (the repository's own script), not here, and describe the sub-features in this file.
Until then, report the restart path as unreachable: name the issue, and do not claim a new run for the same ticket proves it.

## Gotchas

- A reviewer reading "workflow PASS" must not conclude restart works.
