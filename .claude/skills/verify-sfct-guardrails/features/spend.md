# Spend

## Sub-features

- The run budget: a large ticket on the smallest preset stops at Budget exceeded.
- Extend: continues the run without redoing the plan.
- The gateway ledger: the tokens it recorded match the plan spend the run reports.
- The shared inference limit: two runs both pause at their model call, Resume is locked until the limit resets, and a new start is refused with `429 llm_limit`.
- The run-start cap: the next start after the cap is `429 rate_cap` with the cap and when the window frees up.

## How to get to it (user POV)

In the web app, choose a small budget, start a run on a large ticket, and watch the run stop at "Budget exceeded", then press Extend.
The Dev drawer shows the rate and lets the owner trigger the limits on demand.
The owner's script is `./scripts/check-guardrails.sh` on a stack brought up with `AIATM_RATE_CAP_PER_HOUR=50`.

## Driving it with the script driver

`verify.sh` runs `check-guardrails.sh` against the copy.
The check re-runs `stack.sh mock up` with a cap one above what the last hour used, so the environment must stay exported: it is, through `env.sh`.
The ledger comparison reads the gateway on `$AIATM_GATEWAY_DIRECT_URL`.

## Gotchas

- Run counts are per hour and per copy, so a copy that has run many other checks recently has a larger "used" count.
  The check computes the cap from it.
- No real model is called: the mock LLM replies with fixed text, so the numbers are canned.
