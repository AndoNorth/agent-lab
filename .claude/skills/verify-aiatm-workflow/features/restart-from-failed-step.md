# Restart from the failed step

## Sub-features

- A run that fails waits in `FAILED`, with `error.step` and `error.message`, and no gate.
- `restart` (valid only in `FAILED`, no payload) runs the failed step again as a new row with the next `iteration`.
  Steps that are done do not run again: the plan, the job and the branch, and the merge request stay.
- `restart` anywhere else is `409 invalid_state` with the state, and so is `restart` on a cancelled or completed run.
- A failed run is open: its ticket answers `409 ticket_busy` for a new run, until it is restarted or cancelled.
- The tracker shows `failed` while the run waits, and `running` again after the restart.
- `cancel` ends a failed run and puts the ticket back to `ready`.
- A restart does not reset the budget: with the phase allowance spent the run goes to `BUDGET_EXCEEDED` (the unit test `test_a_restart_does_not_reset_the_budget` covers it, the mock stack cannot spend that much).

## How to get to it (user POV)

Open the failed run's page, `/runs/<id>`, and press Restart.
The web side is in [verify-aiatm-web](../../verify-aiatm-web/features/failed-run.md).

## Driving it with the harness

The section `restart from the failed step` of `scripts/check-ticket-agent.sh` runs it on the mock stack:
ticket 7, a codehost `503 until_cleared` rule set after the plan is approved, the run fails at Open MR after five attempts (about a minute), the rule is cleared, `restart`, and the run reaches the merge request gate with `open_mr` iterations `[1, 2]` and one plan and one implement row, then completes.
The section `a run that fails` adds a restart with the cause still there (it fails again, `fetch_ticket` iterations `[1, 2]`), a cancel, and a restart of the cancelled run (`409 invalid_state`).
Run it with `run.sh workflow script -- --skip-local`.

The other steps (fetch ticket, plan, implement, comment) are proved by the Temporal test environment: `cd python && uv run pytest tests/ticket_agent/test_restart.py`.

## Gotchas

- The five attempts of a failing integration call take about 41 seconds of backoff, so each failure the check provokes costs about a minute.
- Failed runs are open now, so a script that starts runs on the same tickets must cancel them first (`cancel_open_runs` in `scripts/lib/n8n.sh` does).
