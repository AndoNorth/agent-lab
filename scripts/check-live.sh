#!/usr/bin/env bash
# check-live.sh
#
# End-to-end check of the live profile: a real local model edits a real repo and the run ends with a real pull
# request. It starts a run on one ticket of the sandbox repo, approves the plan, waits for the agent, and checks
# that the run opened a pull request whose files and tool-call trace match what the run page shows, then
# approves it. At each gate it also reads the ticket and the pull request back from GitHub (verify-sandbox.sh)
# and checks that the label, the pull request and the agent's comment are what the run says.
# A ticket whose plan call asks clarifying questions (BUG-404) stops at the question gate: a person answers on
# the run page and the check carries on, or with --answer it answers every question itself. With --cancel it also starts a second run and cancels it while the agent is working, and checks
# that the harness process is gone within 10 seconds, the run is CANCELLED and the ticket is ready again.
# --cancel-only skips the first run and does only that.
#
# It needs the three stacks up on the live profile, which needs a GPU and the sandbox token (see docs/dev-env-setup.md):
#   AIATM_OLLAMA=host ./scripts/stack.sh live up
# A run takes a few minutes on a small GPU, and it spends only local inference.
#
# Usage:
#   ./scripts/check-live.sh [--ticket ID] [--answer] [--cancel | --cancel-only]
#
#   --ticket ID   the issue number (default: the first ready ticket the tracker offers)
#   --answer      answer the clarifying questions with AIATM_ANSWER_TEXT instead of waiting for a person
#
# Environment: AIATM_N8N_URL, AIATM_STACK_SUFFIX (a second copy of the stacks), AIATM_HARNESS_WAIT_S (default 1500),
# AIATM_HUMAN_WAIT_S (how long to wait for a person to answer, default 900), AIATM_ANSWER_TEXT (the answer given with --answer,
# a fix for the checkout ticket by default) and AIATM_ANSWER_KEYWORD (the word the plan must contain once answered,
# default "retr"), and N8N_API_KEY as every script in this folder.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config

TICKET_ID=""
CANCEL=false
SKIP_RUN=false
ANSWER=false
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket) TICKET_ID="${2:?--ticket needs an id}"; shift 2 ;;
    --answer) ANSWER=true; shift ;;
    --cancel) CANCEL=true; shift ;;
    --cancel-only) CANCEL=true; SKIP_RUN=true; shift ;;
    *) echo "usage: $0 [--ticket ID] [--answer] [--cancel | --cancel-only]" >&2; exit 2 ;;
  esac
done
WAIT_S="${AIATM_HARNESS_WAIT_S:-1500}"
HUMAN_S="${AIATM_HUMAN_WAIT_S:-900}"
AIATM_ANSWER_TEXT="${AIATM_ANSWER_TEXT:-The pay function in src/acme/checkout.py raises a TimeoutError about one call in ten. Retry the payment up to 3 times when it times out, then raise the error.}"
AIATM_ANSWER_KEYWORD="${AIATM_ANSWER_KEYWORD:-retr}"
VERIFY="$(dirname "${BASH_SOURCE[0]}")/verify-sandbox.sh"
RUNNER_CONTAINER="ticket-agent${AIATM_STACK_SUFFIX:-}-agent-runner-1"

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
check() { if [ "$2" = true ]; then pass "$1"; else fail "$1${3:+ ($3)}"; fi; }
j() { curl -s -m 30 "$@"; }
run_view() { j "$AIATM_N8N_URL/webhook/run?id=$1"; }
act() {  # act RUN_ID ACTION [PAYLOAD_JSON]
  j -X POST "$AIATM_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' \
    -d "$(jq -nc --arg id "$1" --arg a "$2" --argjson p "${3:-null}" '{run_id: $id, action: $a, payload: ($p // {})}')"
}

# github_is DESCRIPTION JQ_FILTER: reads the ticket back from GitHub and checks the filter on verify-sandbox's JSON.
# The run moves the label just before it reaches a gate, so a short wait covers the last write.
github_is() {
  local view="" ok=false
  for _ in 1 2 3 4 5; do
    view="$("$VERIFY" --json "$TICKET_ID" 2>&1)" || { sleep 2; continue; }
    [ "$(jq -r "$2" <<<"$view" 2>/dev/null)" = true ] && { ok=true; break; }
    sleep 2
  done
  check "GitHub agrees: $1" "$ok" "$(jq -c '{status: .issue.status, labels: .issue.labels, prs: [.prs[] | {number, state, url}], comments: [.comments[] | .kind]}' <<<"$view" 2>/dev/null || echo "$view" | head -c 200)"
}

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

echo "live check against $AIATM_N8N_URL"

PROFILE="$(j "$AIATM_N8N_URL/webhook/profile")"
check "the profile is live, with the claude_code harness and a local model" "$(jq -r '.profile == "live" and .harness == "claude_code" and (.model_implement | startswith("ollama/"))' <<<"$PROFILE")" "$PROFILE"
[ "$(jq -r '.profile' <<<"$PROFILE")" = live ] || { echo "not on the live profile, stopping"; exit 1; }
MODEL="$(jq -r '.model_implement' <<<"$PROFILE")"

if [ -z "$TICKET_ID" ]; then
  # The first ticket the tracker offers as ready, which on the sandbox repo is a seeded one.
  TICKET_ID="$(j "$AIATM_N8N_URL/webhook/tickets" | jq -r '.[0].id // empty')"
fi
[ -n "$TICKET_ID" ] || { echo "no ready ticket to run on" >&2; exit 2; }
echo "ticket $TICKET_ID, model $MODEL"

start_run() { j -X POST "$AIATM_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$1\",\"budget_preset\":\"${2:-200k}\"}" | jq -r '.run_id // empty'; }

if ! $SKIP_RUN; then
  echo "a run to a pull request"
  RUN_ID="$(start_run "$TICKET_ID")"
  check "the run starts" "$([ -n "$RUN_ID" ] && echo true || echo false)"
  [ -n "$RUN_ID" ] || exit 1
  echo "  run $RUN_ID"
  STATE="$(wait_state "$RUN_ID" 300 AWAITING_PLAN_APPROVAL AWAITING_ANSWER)"
  ANSWERED=false
  # Clarifying questions: a person answers on the run page, or --answer does it. At most 3 rounds, to end a model that never stops asking.
  for _ in 1 2 3; do
    [ "$STATE" = AWAITING_ANSWER ] || break
    VIEW="$(run_view "$RUN_ID")"
    ROUND="$(jq -r '.gate.round' <<<"$VIEW")"
    echo "  the agent asks (round $ROUND):"
    jq -r '.gate.questions[] | "    \(.id). \(.text)"' <<<"$VIEW"
    check "the questions are in the run view, each with an id and a text" "$(jq -r '.gate.kind == "questions" and (.gate.questions | length) > 0 and all(.gate.questions[]; (.id | length) > 0 and (.text | length) > 0)' <<<"$VIEW")"
    github_is "the ticket is labelled needs-input while it waits for the answers" '.issue.status == "needs-input"'
    if $ANSWER; then
      act "$RUN_ID" answer "$(jq -c --arg t "$AIATM_ANSWER_TEXT" '{answers: [.gate.questions[] | {id, text: $t}]}' <<<"$VIEW")" >/dev/null
    else
      echo "  waiting up to ${HUMAN_S}s for a person to answer on the run page (mention \"$AIATM_ANSWER_KEYWORD\" in an answer so the plan check can find it)"
    fi
    for _ in $(seq 1 $((HUMAN_S / 3))); do
      NOW="$(run_view "$RUN_ID")"
      [ "$(jq -r '.state == "AWAITING_ANSWER" and .gate.round == '"$ROUND"'' <<<"$NOW")" = true ] || break
      sleep 3
    done
    ANSWERED=true
    STATE="$(wait_state "$RUN_ID" 300 AWAITING_PLAN_APPROVAL AWAITING_ANSWER)"
  done
  VIEW="$(run_view "$RUN_ID")"
  check "the plan call answers with a plan" "$(jq -r '.state == "AWAITING_PLAN_APPROVAL" and (.gate.plan_md | length) > 40' <<<"$VIEW")" "state $STATE"
  check "the plan step names the local model and its tokens" "$(jq -r --arg m "$MODEL" '[.steps[] | select(.step == "plan")][-1] | .detail.model == $m and .tokens > 0' <<<"$VIEW")"
  if $ANSWERED; then
    check "the plan step that followed the answers carries them" "$(jq -r '[.steps[] | select(.step == "plan" and (.answers | length) > 0)] | length > 0' <<<"$VIEW")"
    check "the plan reflects the answers (it mentions \"$AIATM_ANSWER_KEYWORD\")" "$(jq -r --arg k "$AIATM_ANSWER_KEYWORD" '.gate.plan_md | test($k; "i")' <<<"$VIEW")" "$(jq -r '.gate.plan_md' <<<"$VIEW" | head -c 300)"
  fi
  github_is "the ticket is labelled needs-input at the plan gate" '.issue.status == "needs-input"'
  act "$RUN_ID" approve_plan >/dev/null
  START=$SECONDS
  STATE="$(wait_state "$RUN_ID" "$WAIT_S" AWAITING_MR_REVIEW)"
  echo "  (the agent took $((SECONDS - START))s and the run is $STATE)"
  VIEW="$(run_view "$RUN_ID")"
  check "the run reaches the merge request gate" "$([ "$STATE" = AWAITING_MR_REVIEW ] && echo true || echo false)" "$(jq -c '.error' <<<"$VIEW")"
  check "the pull request is a real https link with files changed" "$(jq -r '(.gate.mr_url | startswith("https://")) and (.gate.files_changed | length) > 0' <<<"$VIEW")"
  check "the implement step shows the model, its turns and its tool calls" "$(jq -r --arg m "$MODEL" '[.steps[] | select(.step == "implement")][0] | .detail.model == $m and .detail.turns > 0 and .detail.tool_calls > 0 and (.detail.job_id | length) > 0' <<<"$VIEW")"
  TRACE="$(j "$AIATM_N8N_URL/webhook/run-trace?id=$RUN_ID&step=implement&iteration=1")"
  check "the trace lists the tool calls, each with its arguments, and results with output" "$(jq -r '[.entries[] | select(.kind == "tool_call")] as $c | ($c | length) > 0 and all($c[]; .args != null and (.summary | length) > 0) and any(.entries[]; .kind == "tool_result")' <<<"$TRACE")"
  check "an edit is among the tool calls" "$(jq -r 'any(.entries[]; .kind == "tool_call" and (.category == "edit" or .category == "write"))' <<<"$TRACE")"
  check "the trace holds no token" "$(jq -r '[.entries[] | (.args // {} | tostring), (.result // "")] | all(test("ghp_|github_pat_|sk-ant-") | not)' <<<"$TRACE")"
  # Implement is not stopped at its allowance yet (the guardrails slice), and the harness counts every turn's whole prompt, so only the count is checked.
  check "the budget counted the agent's tokens" "$(jq -r '.budget.phases.implement.spent > 0' <<<"$VIEW")" "$(jq -c '.budget.phases' <<<"$VIEW")"
  SYNC="$(j "$AIATM_N8N_URL/webhook/run-sync?id=$RUN_ID")"
  check "the tracker and the pull request agree with the run" "$(jq -r '.in_sync == true and .mr.state == "open"' <<<"$SYNC")" "$SYNC"
  MR_URL="$(jq -r '.gate.mr_url' <<<"$VIEW")"
  FILES="$(jq -c '[.gate.files_changed[] | {path, additions, deletions}] | sort_by(.path)' <<<"$VIEW")"
  github_is "the ticket is labelled in-review" '.issue.status == "in-review"'
  github_is "one open pull request from an agent/ branch, the one the run shows ($MR_URL)" "[.prs[] | select(.state == \"open\" and (.head | startswith(\"agent/\")))] | length == 1 and .[0].url == \"$MR_URL\""
  github_is "the issue's timeline shows the pull request" '[.prs[] | select(.state == "open")][0].timeline_linked'
  github_is "the pull request changes the files the run page lists, with the same counts" "[.prs[] | select(.url == \"$MR_URL\")][0].files | map({path: .filename, additions, deletions}) | sort_by(.path) == $FILES"
  act "$RUN_ID" approve_mr >/dev/null
  STATE="$(wait_state "$RUN_ID" 120 COMPLETED)"
  check "approving the merge request completes the run" "$([ "$STATE" = COMPLETED ] && echo true || echo false)" "$STATE"
  github_is "the ticket is labelled done" '.issue.status == "done"'
  github_is "the agent's result comment of this run is on the ticket and links the pull request" "[.comments[] | select(.kind == \"result\" and .run == \"$RUN_ID\" and (.body | contains(\"$MR_URL\")))] | length == 1"
  github_is "the pull request is still open" "[.prs[] | select(.url == \"$MR_URL\")][0].state == \"open\""
  VIEW="$(run_view "$RUN_ID")"
  echo "  pull request: $(jq -r '.result.mr_url // empty' <<<"$VIEW")"
  echo "  spent: $(jq -c '.budget | {total: .spent_tokens, plan: .phases.plan.spent, implement: .phases.implement.spent}' <<<"$VIEW")"
  echo "  steps: $(jq -c '[.steps[] | select(.duration_ms != null) | {step, iteration, s: ((.duration_ms / 1000) | round), tokens}]' <<<"$VIEW")"
fi

if $CANCEL; then
  echo "cancel while the agent is working"
  CANCEL_TICKET="$TICKET_ID"
  # After a full run the first ticket holds a pull request, so the cancel takes another one.
  $SKIP_RUN || CANCEL_TICKET="$(j "$AIATM_N8N_URL/webhook/tickets" | jq -r --arg t "$TICKET_ID" '[.[] | select(.id != $t)][0].id // empty')"
  [ -n "$CANCEL_TICKET" ] || { fail "no second ready ticket to cancel a run on"; echo; echo "$FAILS check(s) failed."; exit 1; }
  CANCEL_RUN="$(start_run "$CANCEL_TICKET")"
  wait_state "$CANCEL_RUN" 300 AWAITING_PLAN_APPROVAL >/dev/null
  act "$CANCEL_RUN" approve_plan >/dev/null
  for _ in $(seq 1 120); do
    [ "$(j "$AIATM_N8N_URL/webhook/run-trace?id=$CANCEL_RUN&step=implement&iteration=1" | jq -r '[.entries[]? | select(.kind == "tool_call")] | length')" -ge 1 ] && break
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
    [ "$(j "$AIATM_N8N_URL/webhook/tickets" | jq -r --arg t "$CANCEL_TICKET" 'any(.[]; .id == $t)')" = true ] && break
    sleep 1
  done
  check "the ticket is ready again" "$(j "$AIATM_N8N_URL/webhook/tickets" | jq -r --arg t "$CANCEL_TICKET" 'any(.[]; .id == $t and .status == "ready")')"
fi

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
