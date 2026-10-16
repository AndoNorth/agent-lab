#!/usr/bin/env bash
# check-live.sh
#
# End-to-end check of the live profile: a real local model edits a real repo and the run ends with a real pull
# request. It starts a run on one ticket of the sandbox repo, approves the plan, waits for the agent, and checks
# that the run opened a pull request whose files and tool-call trace match what the run page shows, then
# approves it. With --cancel it also starts a second run and cancels it while the agent is working, and checks
# that the harness process is gone within 10 seconds, the run is CANCELLED and the ticket is ready again.
# --cancel-only skips the first run and does only that.
#
# It needs the three stacks up on the live profile, which needs a GPU and the sandbox token (see docs/dev-env-setup.md):
#   OLLAMA=host ./scripts/stack.sh live up
# A run takes a few minutes on a small GPU, and it spends only local inference.
#
# Usage:
#   ./scripts/check-live.sh [--ticket ID] [--cancel | --cancel-only]
#
# Environment: N8N_URL, STACK_SUFFIX (a second copy of the stacks), HARNESS_WAIT_S (default 1500)
# and N8N_API_KEY as every script in this folder.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config

TICKET_ID=""
CANCEL=false
SKIP_RUN=false
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket) TICKET_ID="${2:?--ticket needs an id}"; shift 2 ;;
    --cancel) CANCEL=true; shift ;;
    --cancel-only) CANCEL=true; SKIP_RUN=true; shift ;;
    *) echo "usage: $0 [--ticket ID] [--cancel | --cancel-only]" >&2; exit 2 ;;
  esac
done
WAIT_S="${HARNESS_WAIT_S:-1500}"
RUNNER_CONTAINER="ticket-agent${STACK_SUFFIX:-}-agent-runner-1"

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
check() { if [ "$2" = true ]; then pass "$1"; else fail "$1${3:+ ($3)}"; fi; }
j() { curl -s -m 30 "$@"; }
run_view() { j "$N8N_URL/webhook/run?id=$1"; }
act() { j -X POST "$N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "$(jq -nc --arg id "$1" --arg a "$2" '{run_id: $id, action: $a}')"; }

# wait_state RUN_ID SECONDS STATE...  ->  prints the state it stopped at (a terminal state also stops the wait)
wait_state() {
  local id="$1" limit="$2" state
  shift 2
  local deadline=$((SECONDS + limit))
  while [ "$SECONDS" -lt "$deadline" ]; do
    state="$(run_view "$id" | jq -r '.state // empty')"
    for want in "$@" FAILED CANCELLED; do [ "$state" != "$want" ] || { echo "$state"; return; }; done
    sleep 3
  done
  echo "${state:-timeout}"
}

harness_processes() { docker exec "$RUNNER_CONTAINER" sh -c 'n=0; for c in /proc/[0-9]*/comm; do case "$(cat "$c" 2>/dev/null)" in claude) n=$((n+1)) ;; esac; done; echo $n' 2>/dev/null || echo "?"; }

echo "live check against $N8N_URL"

PROFILE="$(j "$N8N_URL/webhook/profile")"
check "the profile is live, with the claude_code harness and a local model" "$(jq -r '.profile == "live" and .harness == "claude_code" and (.model_implement | startswith("ollama/"))' <<<"$PROFILE")" "$PROFILE"
[ "$(jq -r '.profile' <<<"$PROFILE")" = live ] || { echo "not on the live profile, stopping"; exit 1; }
MODEL="$(jq -r '.model_implement' <<<"$PROFILE")"

if [ -z "$TICKET_ID" ]; then
  # The first ticket the tracker offers as ready, which on the sandbox repo is a seeded one.
  TICKET_ID="$(j "$N8N_URL/webhook/tickets" | jq -r '.[0].id // empty')"
fi
[ -n "$TICKET_ID" ] || { echo "no ready ticket to run on" >&2; exit 2; }
echo "ticket $TICKET_ID, model $MODEL"

start_run() { j -X POST "$N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$1\",\"budget_preset\":\"${2:-200k}\"}" | jq -r '.run_id // empty'; }

if ! $SKIP_RUN; then
  echo "a run to a pull request"
  RUN_ID="$(start_run "$TICKET_ID")"
  check "the run starts" "$([ -n "$RUN_ID" ] && echo true || echo false)"
  [ -n "$RUN_ID" ] || exit 1
  STATE="$(wait_state "$RUN_ID" 300 AWAITING_PLAN_APPROVAL)"
  VIEW="$(run_view "$RUN_ID")"
  check "the plan call answers with a plan" "$(jq -r '.state == "AWAITING_PLAN_APPROVAL" and (.gate.plan_md | length) > 40' <<<"$VIEW")" "state $STATE"
  check "the plan step names the local model and its tokens" "$(jq -r --arg m "$MODEL" '[.steps[] | select(.step == "plan")][0] | .detail.model == $m and .tokens > 0' <<<"$VIEW")"
  act "$RUN_ID" approve_plan >/dev/null
  START=$SECONDS
  STATE="$(wait_state "$RUN_ID" "$WAIT_S" AWAITING_MR_REVIEW)"
  echo "  (the agent took $((SECONDS - START))s and the run is $STATE)"
  VIEW="$(run_view "$RUN_ID")"
  check "the run reaches the merge request gate" "$([ "$STATE" = AWAITING_MR_REVIEW ] && echo true || echo false)" "$(jq -c '.error' <<<"$VIEW")"
  check "the pull request is a real https link with files changed" "$(jq -r '(.gate.mr_url | startswith("https://")) and (.gate.files_changed | length) > 0' <<<"$VIEW")"
  check "the implement step shows the model, its turns and its tool calls" "$(jq -r --arg m "$MODEL" '[.steps[] | select(.step == "implement")][0] | .detail.model == $m and .detail.turns > 0 and .detail.tool_calls > 0 and (.detail.job_id | length) > 0' <<<"$VIEW")"
  TRACE="$(j "$N8N_URL/webhook/run-trace?id=$RUN_ID&step=implement&iteration=1")"
  check "the trace lists the tool calls, each with its arguments, and results with output" "$(jq -r '[.entries[] | select(.kind == "tool_call")] as $c | ($c | length) > 0 and all($c[]; .args != null and (.summary | length) > 0) and any(.entries[]; .kind == "tool_result")' <<<"$TRACE")"
  check "an edit is among the tool calls" "$(jq -r 'any(.entries[]; .kind == "tool_call" and (.category == "edit" or .category == "write"))' <<<"$TRACE")"
  check "the trace holds no token" "$(jq -r '[.entries[] | (.args // {} | tostring), (.result // "")] | all(test("ghp_|github_pat_|sk-ant-") | not)' <<<"$TRACE")"
  check "the budget counted the agent's tokens" "$(jq -r '.budget.phases.implement.spent > 0 and .budget.phases.implement.spent <= .budget.phases.implement.allowance' <<<"$VIEW")" "$(jq -c '.budget.phases' <<<"$VIEW")"
  SYNC="$(j "$N8N_URL/webhook/run-sync?id=$RUN_ID")"
  check "the tracker and the pull request agree with the run" "$(jq -r '.in_sync == true and .mr.state == "open"' <<<"$SYNC")" "$SYNC"
  act "$RUN_ID" approve_mr >/dev/null
  STATE="$(wait_state "$RUN_ID" 120 COMPLETED)"
  check "approving the merge request completes the run" "$([ "$STATE" = COMPLETED ] && echo true || echo false)" "$STATE"
  echo "  pull request: $(run_view "$RUN_ID" | jq -r '.result.mr_url // empty')"
  echo "  spent: $(run_view "$RUN_ID" | jq -c '.budget | {total: .spent_tokens, plan: .phases.plan.spent, implement: .phases.implement.spent}')"
fi

if $CANCEL; then
  echo "cancel while the agent is working"
  CANCEL_TICKET="$TICKET_ID"
  # After a full run the first ticket holds a pull request, so the cancel takes another one.
  $SKIP_RUN || CANCEL_TICKET="$(j "$N8N_URL/webhook/tickets" | jq -r --arg t "$TICKET_ID" '[.[] | select(.id != $t)][0].id // empty')"
  [ -n "$CANCEL_TICKET" ] || { fail "no second ready ticket to cancel a run on"; echo; echo "$FAILS check(s) failed."; exit 1; }
  CANCEL_RUN="$(start_run "$CANCEL_TICKET")"
  wait_state "$CANCEL_RUN" 300 AWAITING_PLAN_APPROVAL >/dev/null
  act "$CANCEL_RUN" approve_plan >/dev/null
  for _ in $(seq 1 120); do
    [ "$(j "$N8N_URL/webhook/run-trace?id=$CANCEL_RUN&step=implement&iteration=1" | jq -r '[.entries[]? | select(.kind == "tool_call")] | length')" -ge 1 ] && break
    sleep 2
  done
  check "the harness process is running before the cancel" "$([ "$(harness_processes)" != 0 ] && echo true || echo false)" "processes: $(harness_processes)"
  T0=$SECONDS
  act "$CANCEL_RUN" cancel >/dev/null
  GONE=false
  for _ in $(seq 1 60); do
    if [ "$(harness_processes)" = 0 ]; then GONE=true; break; fi
    sleep 0.5
  done
  TOOK=$((SECONDS - T0))
  check "the harness process is gone within 10 seconds of the cancel" "$GONE" "after ${TOOK}s"
  [ "$TOOK" -le 10 ] && pass "the cancel took ${TOOK}s" || fail "the cancel took ${TOOK}s"
  STATE="$(wait_state "$CANCEL_RUN" 20 CANCELLED)"
  check "the run is CANCELLED" "$([ "$STATE" = CANCELLED ] && echo true || echo false)" "$STATE"
  for _ in $(seq 1 20); do
    [ "$(j "$N8N_URL/webhook/tickets" | jq -r --arg t "$CANCEL_TICKET" 'any(.[]; .id == $t)')" = true ] && break
    sleep 1
  done
  check "the ticket is ready again" "$(j "$N8N_URL/webhook/tickets" | jq -r --arg t "$CANCEL_TICKET" 'any(.[]; .id == $t and .status == "ready")')"
fi

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
