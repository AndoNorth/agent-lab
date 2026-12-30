#!/usr/bin/env bash
# check-guardrails.sh
#
# End-to-end check of the guardrails (slice 7) through n8n, on the mock profile, with each one shown on demand the
# way the Dev drawer does:
#   - budget: a large ticket on the smallest preset stops at Budget exceeded, Extend continues it without redoing
#     the plan, and a second one is cancelled at the gate. The gateway ledger matches the run's reported plan spend.
#   - pause and resume at a step boundary, and cancel from PAUSED
#   - retries: an injected tracker outage shows as a retry on the run, a cancel during the retries ends the run, and
#     an outage that outlasts every attempt ends FAILED with the step and the message
#   - the shared inference limit: two runs both pause at their model call, Resume is locked until the limit has
#     reset, and a new start is refused with 429 llm_limit
#   - Dev reset refuses while a run is going, and is allowed with force
#   - worker offline: a start is a 503 and creates no run, an existing run reads degraded, and the run list and
#     GET /rate degrade instead of hanging. The worker is stopped with docker and started again.
#   - the run-start cap: the stack is brought up again with a cap one above what has been used, the next start
#     passes and the one after is a 429 with the cap in the body
#
# It is a local integration check and is not part of CI: run it before pushing a change to the workflow, the gateway,
# the budget or the retry code (docs/guides/dev-env-setup.md, "Guardrails and the Dev drawer"). It takes about 4.5 minutes.
#
# It starts about a dozen runs, so the stack must have been brought up with the hourly cap raised, and the script
# stops at once if it was not:
#   SFCT_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
# It does not depend on what an earlier script left: it cancels every open run first, and on exit, however it ends,
# it clears the injected failures and latency, restores the limits, starts the worker if it stopped it, puts the
# run-start cap back and cancels every run that is still open. Run it with the same environment the stack was
# started with (SFCT_STACK_SUFFIX, the ports and env files of a second copy).
#
# Usage:
#   ./scripts/check-guardrails.sh [--skip-offline]
#   SFCT_N8N_URL=http://localhost:21678 SFCT_MOCK_ADMIN_DIRECT_URL=http://localhost:21000/_admin SFCT_GATEWAY_DIRECT_URL=http://localhost:21400 ./scripts/check-guardrails.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${SFCT_INTEGRATION_KEY:?SFCT_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"
SKIP_OFFLINE=false
[ "${1:-}" != --skip-offline ] || SKIP_OFFLINE=true
SFCT_GATEWAY_DIRECT_URL="${SFCT_GATEWAY_DIRECT_URL:-http://localhost:8400}"
WORKER_CONTAINER="ticket-agent${SFCT_STACK_SUFFIX:-}-worker-1"
llm_mode_fixed
curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null || { echo "could not reset the mock service at $SFCT_MOCK_ADMIN_DIRECT_URL" >&2; exit 2; }

FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

# Whatever the script changes is put back, so a failed check does not leave the stack limited or broken.
cleanup() {
  curl -s -X POST "$SFCT_N8N_URL/webhook/dev/failures" -H 'Content-Type: application/json' -d '{"clear":true}' >/dev/null || true
  curl -s -X POST "$SFCT_N8N_URL/webhook/dev/latency" -H 'Content-Type: application/json' -d '{"reset":true}' >/dev/null || true
  curl -s -X POST "$SFCT_N8N_URL/webhook/dev/llm-limit" -H 'Content-Type: application/json' -d '{"tokens_per_minute":600000,"max_concurrent":1}' >/dev/null || true
  docker start "$WORKER_CONTAINER" >/dev/null 2>&1 || true
  # The cap section brings the stack up with a low cap, and a failure in it must not leave it that way.
  if [ -n "${CAP_LOWERED:-}" ]; then
    SFCT_RATE_CAP_PER_HOUR="$START_CAP" "$(dirname "${BASH_SOURCE[0]}")/stack.sh" mock up >/dev/null 2>&1 || echo "stack.sh mock up failed, bring the stack up again" >&2
    CAP_LOWERED=""
  fi
  cancel_open_runs || true
  restore_llm_mode
}
trap cleanup EXIT

req() {  # req METHOD PATH [JSON]  ->  sets STATUS and BODY
  local method="$1" path="$2" data="${3:-}" out args
  args=(-s -m 40 -w $'\n%{http_code}' -X "$method" "$SFCT_N8N_URL$path" -H 'Content-Type: application/json')
  [ -n "$data" ] && args+=(-d "$data")
  out="$(curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

check() {  # check DESCRIPTION EXPECTED_STATUS JQ_FILTER
  local desc="$1" expected="$2" filter="${3:-true}"
  if [ "$STATUS" = "$expected" ] && [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ]; then pass "$desc"; else fail "$desc (status $STATUS, body: ${BODY:0:240})"; fi
}

wait_run() {  # wait_run RUN_ID JQ_FILTER [TRIES]  ->  polls the run until the filter is true on its view
  local id="$1" filter="$2" tries="${3:-40}"
  for _ in $(seq 1 "$tries"); do
    req GET "/webhook/run?id=$id"
    [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ] && return 0
    sleep 1
  done
  return 1
}

act() { req POST /webhook/run-action "$(jq -nc --arg id "$RUN_ID" --arg a "$1" --argjson p "${2:-null}" '{run_id: $id, action: $a, payload: $p}')"; }
# A ticket holds one run until it is terminal, and a cancel is asked, not instant, so a busy start is retried briefly.
start() {
  for _ in $(seq 1 20); do
    req POST /webhook/runs "$(jq -nc --arg t "$1" --arg p "${2:-100k}" '{ticket_id: $t, budget_preset: $p}')"
    [ "$STATUS" = 409 ] && [ "$(jq -r .error <<<"$BODY")" = ticket_busy ] || break
    sleep 1
  done
  RUN_ID=""
  case "$STATUS" in 2??) RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")" ;; *) echo "  (start of ticket $1 was refused: $STATUS ${BODY:0:160})" ;; esac
}
dev() { req POST "/webhook/dev/$1" "$2"; }
gateway() { curl -s -m 10 -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" "$@"; }

# The mock issues in seed order: 2 is the small HOOK-102, and 3, 5 and 9 carry the sim:large label.
SMALL=2
LARGE_A=3
LARGE_B=5

echo "guardrails check against $SFCT_N8N_URL"

# This script starts about a dozen runs, so the stack must have been brought up with the hourly cap raised, and the
# last hour must not have used much of it (each run of this script uses 14). Say so now instead of failing on a mystery
# 429 later. START_CAP is what the stack is put back to.
req GET /webhook/rate
START_CAP="$(jq -r '.cap // 0' <<<"$BODY")"
FREE="$(jq -r '(.cap // 0) - (.used // 0)' <<<"$BODY")"
[ "$FREE" -ge 20 ] || { echo "this stack allows $FREE more run starts this hour (cap $START_CAP), and this check needs 20: SFCT_RATE_CAP_PER_HOUR=200 ./scripts/stack.sh mock up" >&2; exit 2; }
# Whatever an earlier script left open holds its ticket, so start from no open run.
cancel_open_runs

echo "budget"
start "$SMALL" 100k
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
PLAN_SPENT="$(jq -r '.budget.phases.plan.spent' <<<"$BODY")"
LEDGER="$(gateway "$SFCT_GATEWAY_DIRECT_URL/runs/$RUN_ID/usage?job_id=$RUN_ID-plan-1")"
[ "$(jq -r '.input_tokens + .output_tokens' <<<"$LEDGER")" = "$PLAN_SPENT" ] && [ "$PLAN_SPENT" -gt 0 ] \
  && pass "the gateway ledger matches the plan spend the run reports ($PLAN_SPENT tokens)" \
  || fail "ledger ${LEDGER:0:200} does not match the reported plan spend $PLAN_SPENT"
act cancel

start "$LARGE_A" 100k
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
act approve_plan
wait_run "$RUN_ID" '.state == "BUDGET_EXCEEDED"' || true
check "a large ticket on 100k stops at Budget exceeded with the spend equal to the allowance" 200 \
  '.state == "BUDGET_EXCEEDED" and .gate.kind == "budget" and .gate.phase == "implement" and .gate.spent == .gate.allowance and .gate.allowance == 70000 and .gate.default_extend_tokens == 70000 and .steps[-1].last_error != null'
check "the run keeps the plan it already paid for as one finished row" 200 '[.steps[] | select(.step == "plan")] | length == 1'
act extend_budget '{"tokens":0}'
check "an extension of zero tokens is a 400" 400 '.error == "invalid_payload"'
act extend_budget
check "Extend is accepted and the run is working again" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
check "the run continues to the MR gate from the pushed work in progress, without a second plan" 200 \
  '.state == "AWAITING_MR_REVIEW" and ([.steps[] | select(.step == "plan")] | length == 1) and ([.steps[] | select(.step == "implement")] | length == 2) and .mr.commits == 2 and .budget.phases.implement.allowance == 140000'
act approve_mr
wait_run "$RUN_ID" '.state == "COMPLETED"' || true
check "and completes after the review" 200 '.state == "COMPLETED"'

start "$LARGE_B" 100k
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
act approve_plan
wait_run "$RUN_ID" '.state == "BUDGET_EXCEEDED"' || true
act cancel
check "cancel from Budget exceeded is accepted" 202 '.state == "CANCELLED"'
wait_run "$RUN_ID" '.state == "CANCELLED" and .gate == null' || true
check "the cancelled run has no gate" 200 '.state == "CANCELLED" and .gate == null'

echo "pause and resume"
dev latency '{"target":"llm","ms":4000}'
start "$SMALL" 100k
act pause
check "pause is accepted while the run is working, and says it is pausing" 202 '.state == "RUNNING"'
req GET "/webhook/run?id=$RUN_ID"
check "the view shows the pause as requested" 200 '.pause_requested == true or .state == "PAUSED"'
wait_run "$RUN_ID" '.state == "PAUSED"' || true
check "the run reaches PAUSED at a step boundary with the reason user" 200 '.state == "PAUSED" and .pause.reason == "user" and .pause_requested == false'
act resume
check "resume is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' 60 || true
check "the run carries on to the plan gate" 200 '.state == "AWAITING_PLAN_APPROVAL" and .pause == null'
act resume
check "resume when the run is not paused is a 409 invalid_state" 409 '.error == "invalid_state"'
act cancel
dev latency '{"reset":true}'
start "$SMALL" 100k
act pause
wait_run "$RUN_ID" '.state == "PAUSED"' || true
act cancel
check "cancel from PAUSED is accepted" 202 '.state == "CANCELLED"'

echo "retries"
dev failures '{"target":"tracker","mode":"503","until_cleared":true}'
check "a failure rule is accepted by the Dev API" 200 '.failures | length == 1'
start "$SMALL" 100k
wait_run "$RUN_ID" '.retry != null and .retry.attempt >= 2' 45 || true
check "an outage shows as a retry on the run with the attempt, the limit and the last error" 200 \
  '.state == "RUNNING" and .retry.step == "fetch_ticket" and .retry.attempt >= 2 and .retry.max_attempts == 5 and (.retry.last_error | length) > 0 and .retry.next_retry_at != null and .steps[0].status == "retrying"'
act cancel
check "cancel during the retries is accepted" 202 '.state == "CANCELLED"'
wait_run "$RUN_ID" '.state == "CANCELLED"' || true
check "and the run ends CANCELLED" 200 '.state == "CANCELLED" and .retry == null'
start "$SMALL" 100k
echo "  (an outage that lasts every attempt takes about a minute)"
wait_run "$RUN_ID" '.state == "FAILED"' 120 || true
check "an outage that outlasts every attempt ends FAILED with the step and the message" 200 \
  '.state == "FAILED" and .error.step == "fetch_ticket" and (.error.message | length) > 0 and .steps[0].attempts == 5'
dev failures '{"clear":true}'
check "the failure rules are cleared" 200 '.failures | length == 0'
# A FAILED run waits for a restart and still holds its ticket, and Dev reset does not end runs, so without this cancel
# the dev reset and worker offline sections cannot start their own run on the ticket.
act cancel
wait_run "$RUN_ID" '.state == "CANCELLED"' || true

echo "shared inference limit"
# The mock plan call is a few hundred tokens, so a window of 300 is full after one call. Three runs are started with the
# model slowed down (on tickets not used before, so no start waits for an earlier run to finish), so the first one is in its call when the window is lowered, and the other two meet a full window.
# The earlier sections spent tokens, and the window of a minute must be empty or the first run is held too.
for _ in $(seq 1 70); do
  req GET /webhook/rate
  [ "$(jq -r '.window_tokens' <<<"$BODY")" = 0 ] && break
  sleep 1
done
dev latency '{"target":"llm","ms":5000}'
start 7 100k
RUN_A="$RUN_ID"
start 8 100k
RUN_B="$RUN_ID"
start 9 100k
RUN_C="$RUN_ID"
dev llm-limit '{"tokens_per_minute":300}'
check "the token window is lowered through the Dev API" 200 '.tpm_limit == 300'
wait_run "$RUN_A" '.state == "AWAITING_PLAN_APPROVAL"' 40 || true
dev latency '{"reset":true}'
RUN_ID="$RUN_A"
act cancel
for r in "$RUN_B" "$RUN_C"; do
  wait_run "$r" '.state == "PAUSED"' 60 || true
  check "a run reaching its model call under the full window pauses with the reason rate_limit" 200 '.state == "PAUSED" and .pause.reason == "rate_limit" and (.pause.resume_after | length) > 0'
done
RESUME_AFTER="$(jq -r '.pause.resume_after' <<<"$BODY")"
req GET /webhook/rate
check "the rate endpoint reports the limit with a blocked_until" 200 '.llm_blocked_until != null and .tpm_limit == 300 and .window_tokens >= 300'
start 1 100k
check "a new start is refused with 429 llm_limit, naming when it lifts" 429 '.error == "llm_limit" and .retry_after_s > 0 and .blocked_until != null'
RUN_ID="$RUN_B"
act resume
check "Resume is locked until the limit has reset: 409 rate_limited with the time" 409 '.error == "rate_limited" and .state == "PAUSED" and .resume_after != null'
dev llm-limit '{"tokens_per_minute":600000}'
[ "$RESUME_AFTER" != null ] || RESUME_AFTER="$(date -u -d '+65 seconds' +%Y-%m-%dT%H:%M:%SZ)"
now="$(date +%s)"; until_ts="$(date -d "$RESUME_AFTER" +%s)"
[ "$until_ts" -le "$now" ] || { echo "  (waiting $((until_ts - now + 2))s for the window to reset)"; sleep $((until_ts - now + 2)); }
for r in "$RUN_B" "$RUN_C"; do
  RUN_ID="$r"
  act resume
  check "after the reset Resume works" 202 '.state == "RUNNING"'
  wait_run "$r" '.state == "AWAITING_PLAN_APPROVAL"' 40 || true
  check "and the run plans" 200 '.state == "AWAITING_PLAN_APPROVAL"'
  act cancel
done

echo "dev reset"
start "$SMALL" 100k
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
dev reset '{}'
check "Reset data refuses while a run is going" 409 '.error == "runs_active" and .active >= 1'
dev reset '{"force":true}'
check "and goes ahead with force" 200 '.status == "reset"'
act cancel

if [ "$SKIP_OFFLINE" = true ]; then
  echo "worker offline: skipped"
else
  echo "worker offline"
  start "$SMALL" 100k
  check "the worker-offline section starts its own run, not one an earlier section left holding the ticket" 202 \
    ".run_id | startswith(\"run-$SMALL-\")"
  wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
  OFFLINE_RUN="$RUN_ID"
  req GET /webhook/runs
  RUNS_BEFORE="$(jq 'length' <<<"$BODY")"
  docker stop "$WORKER_CONTAINER" >/dev/null
  echo "  (worker stopped; waiting for its last poll to age out, up to two minutes)"
  for _ in $(seq 1 130); do
    req POST /webhook/runs '{"ticket_id":"6","budget_preset":"100k"}'
    [ "$STATUS" = 503 ] && break
    # A start that got through before the poller aged out is a real run, and a 409 for its ticket is not the answer wanted.
    sleep 1
  done
  check "a start with the worker stopped is a 503 worker_unavailable" 503 '.error == "worker_unavailable"'
  req GET /webhook/runs
  [ "$(jq 'length' <<<"$BODY")" -le "$((RUNS_BEFORE + 1))" ] && pass "and no run is created by the refused start" || fail "the refused start created a run"
  req GET "/webhook/run?id=$OFFLINE_RUN"
  check "an existing run reads degraded: UNKNOWN, no gate, no rate" 200 '.degraded == true and .state == "UNKNOWN" and .gate == null and .rate == null'
  req GET /webhook/runs
  check "the run list shows it as UNKNOWN with no spend" 200 '[.[] | select(.run_id == "'"$OFFLINE_RUN"'")][0] | .state == "UNKNOWN" and .spent_tokens == null'
  req GET /webhook/rate
  check "the rate endpoint still answers, marked degraded" 200 '.degraded == true and .cap > 0'
  RUN_ID="$OFFLINE_RUN"
  act cancel
  check "an action with the worker stopped is a 503" 503 '.error == "worker_unavailable"'
  docker start "$WORKER_CONTAINER" >/dev/null
  wait_run "$OFFLINE_RUN" '.state == "AWAITING_PLAN_APPROVAL" and (.degraded | not)' 90 || true
  check "after the worker is back the run is readable again, as it was left" 200 '.state == "AWAITING_PLAN_APPROVAL" and (.degraded | not)'
  RUN_ID="$OFFLINE_RUN"
  act cancel
fi

echo "run-start cap"
req GET /webhook/rate
USED="$(jq -r '.used' <<<"$BODY")"
CAP=$((USED + 1))
echo "  (bringing the stack up again with SFCT_RATE_CAP_PER_HOUR=$CAP, $USED runs are in the last hour)"
CAP_LOWERED=1
SFCT_RATE_CAP_PER_HOUR="$CAP" "$(dirname "${BASH_SOURCE[0]}")/stack.sh" mock up >/dev/null 2>&1 || { echo "stack.sh mock up failed" >&2; exit 2; }
for _ in $(seq 1 60); do curl -fs -m 3 "$SFCT_N8N_URL/webhook/rate" >/dev/null 2>&1 && break; sleep 1; done
# The worker needs a moment to poll again after the recreate, which a start waits for.
for _ in $(seq 1 60); do start 1 100k; [ "$STATUS" != 503 ] && break; sleep 2; done
check "the start under the cap is accepted" 202 '.run_id | startswith("run-")'
act cancel
req GET "/webhook/runs"
REFUSED_BEFORE="$(jq '[.[] | select(.ticket_id == "4")] | length' <<<"$BODY")"
start 4 100k
check "the next start is a 429 rate_cap with the numbers and when the window frees up" 429 ".error == \"rate_cap\" and .used == $CAP and .cap == $CAP and .retry_after_s > 0"
req GET "/webhook/runs"
[ "$(jq '[.[] | select(.ticket_id == "4")] | length' <<<"$BODY")" = "$REFUSED_BEFORE" ] && pass "and no run is created for it" || fail "the refused start created a run"

# The cleanup on exit puts the cap back to START_CAP and cancels what is still open.

echo
if [ "$FAILS" -eq 0 ]; then echo "All guardrail checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
