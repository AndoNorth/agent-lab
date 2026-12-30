#!/usr/bin/env bash
# check-jira-tracker.sh
#
# End-to-end check of the JIRA tracker (read-only, through acli) with the GitHub code host, through n8n and the whole
# worker path, on the mock profile where acli is a fake over the mock JIRA:
#   1. the Start page lists only the To Do tickets that carry the sandbox label, each with its team
#   2. a run through both gates ends COMPLETED, its tracker writes are recorded as skipped (the comment step is skipped,
#      no warning, no failure), the run view and the Tracker and MR check say the tracker is read-only, and the pull
#      request is open
#   3. a ticket without the label cannot be run: the run fails reading it
#   4. the mock JIRA holds the same tickets, byte for byte, after the runs: nothing was written
# The runs it started are cancelled when the check ends, so a failed check leaves no open run to stop the next backend switch.
#
# Needs the stack up with the JIRA tracker (the mock profile needs no GPU, network, token or JIRA login):
#   SFCT_TRACKER_BACKEND=jira ./scripts/stack.sh mock up
#
# Usage:
#   ./scripts/check-jira-tracker.sh [--ticket KEY]
#
# Environment (the same names stack.sh takes, so a second copy of the stacks works too):
#   SFCT_N8N_URL, SFCT_MOCK_APIS_PORT

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"

TICKET_ID=HOOK-102
UNLABELLED=HOOK-101
[ "${1:-}" != --ticket ] || TICKET_ID="${2:?--ticket needs a key}"
MOCK_JIRA="http://localhost:${SFCT_MOCK_APIS_PORT:-8000}/jira"

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
check() { if [ "$2" = true ]; then pass "$1"; else fail "$1${3:+ ($3)}"; fi; }

api() { curl -s -m 30 "$@"; }
view() { api "$SFCT_N8N_URL/webhook/run?id=$1"; }
act() { api -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$1\",\"action\":\"$2\"}" >/dev/null; }
start() { api -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$1\",\"budget_preset\":\"200k\"}" | jq -r '.run_id // empty'; }
wait_state() {  # wait_state RUN_ID STATE [SECONDS]
  local s
  for _ in $(seq 1 "${3:-60}"); do
    s="$(view "$1" | jq -r '.state // empty')"
    [ "$s" = "$2" ] && return 0
    sleep 1
  done
  return 1
}
jira_state() { curl -fs -m 20 "$MOCK_JIRA/rest/api/3/search?maxResults=100&jql=" | jq -S '.issues | sort_by(.key)'; }

PROFILE="$(api "$SFCT_N8N_URL/webhook/profile")"
[ "$(jq -r '.tracker' <<<"$PROFILE")" = "jira" ] \
  || { echo "the stack is not running the JIRA tracker: $PROFILE" >&2; exit 2; }
echo "jira tracker check: ticket $TICKET_ID"
BEFORE="$(mktemp)"
# A run that stops short of COMPLETED is still open (a failed run waits for a restart), and stack.sh refuses the next
# backend switch while it is. So the two runs this check starts are cancelled on any exit, and only those, since the stack
# may be a person's own.
cleanup() {
  local id
  for id in ${RUN_ID:-} ${BAD:-}; do cancel_run "$id" || true; done
  rm -f "$BEFORE"
}
trap cleanup EXIT
jira_state >"$BEFORE"

echo "the Start page"
TICKETS="$(api "$SFCT_N8N_URL/webhook/tickets")"
check "the ticket is listed" "$(jq -r --arg id "$TICKET_ID" 'any(.[]; .id == $id and .read_only == true)' <<<"$TICKETS")"
check "only tickets with the sandbox label are listed" "$(jq -r 'length > 0 and all(.[]; .labels | index("aiatm-sandbox"))' <<<"$TICKETS")"
check "a ticket without the label is not listed" "$(jq -r --arg id "$UNLABELLED" 'any(.[]; .id == $id) | not' <<<"$TICKETS")"
# The mock JIRA holds a Done, a Rejected and an In Progress ticket that carry the label: only To Do is dispatched.
check "every listed ticket is To Do, and a Done, Rejected or In Progress one is not offered" "$(jq -r 'all(.[]; .tracker_status == "To Do") and (map(.id) | index("HOOK-901") == null and index("BILL-901") == null and index("AUTH-901") == null)' <<<"$TICKETS")"
check "every listed ticket names its team" "$(jq -r 'all(.[]; .team == "Backend" or .team == "Infrastructure") and (map(.team) | unique | length == 2)' <<<"$TICKETS")"

echo "a run through both gates"
RUN_ID="$(start "$TICKET_ID")"
[ -n "$RUN_ID" ] || { fail "the run did not start"; exit 1; }
wait_state "$RUN_ID" AWAITING_PLAN_APPROVAL && pass "the run reaches the plan gate" || fail "no plan gate"
check "the run view marks the ticket read-only from the first step" "$(view "$RUN_ID" | jq -r '.ticket.read_only == true and .ticket.key == "'"$TICKET_ID"'"')"
act "$RUN_ID" approve_plan
wait_state "$RUN_ID" AWAITING_MR_REVIEW && pass "the run reaches the MR gate" || fail "no MR gate"
SYNC="$(api "$SFCT_N8N_URL/webhook/run-sync?id=$RUN_ID")"
check "the Tracker and MR check says the tracker is read-only, and is in sync" "$(jq -r '.tracker.read_only == true and .tracker.in_sync == true and .in_sync == true and .mr.in_sync == true' <<<"$SYNC")" "$SYNC"
act "$RUN_ID" approve_mr
wait_state "$RUN_ID" COMPLETED && pass "the run completes" || fail "the run did not complete: $(view "$RUN_ID" | jq -c '{state, error}')"

echo "the result"
VIEW="$(view "$RUN_ID")"
check "the run has no warning and no error" "$(jq -r '.warnings == [] and .error == null' <<<"$VIEW")" "$(jq -c '{warnings, error}' <<<"$VIEW")"
check "the comment step is recorded as skipped, the others as done" "$(jq -r '[.steps[] | select(.step == "comment") | .status] == ["skipped"] and ([.steps[] | select(.step != "comment") | .status] | all(. == "done"))' <<<"$VIEW")" "$(jq -c '[.steps[] | {step, status}]' <<<"$VIEW")"
check "the tracker writes are listed as skipped (status and comment)" "$(jq -r '([.skipped[].kind] | unique) == ["tracker_comment", "tracker_status"]' <<<"$VIEW")" "$(jq -c '.skipped' <<<"$VIEW")"
check "the result carries the pull request and no comment id" "$(jq -r '(.result.mr_url | startswith("http")) and .result.comment_id == null' <<<"$VIEW")" "$(jq -c '.result' <<<"$VIEW")"
check "the pull request is open on the code host" "$(jq -r '.mr.url | startswith("http")' <<<"$VIEW")"

echo "a ticket without the label"
BAD="$(start "$UNLABELLED")"
if [ -n "$BAD" ]; then
  wait_state "$BAD" FAILED 90 && pass "the run fails reading the unlabelled ticket" || fail "the run for an unlabelled ticket did not fail: $(view "$BAD" | jq -c '{state, error}')"
  check "it failed at the first step, with the label rule in the message" "$(view "$BAD" | jq -r '.error.step == "fetch_ticket" and (.error.message | test("aiatm-sandbox"))')" "$(view "$BAD" | jq -c .error)"
  act "$BAD" cancel
else
  fail "the run for the unlabelled ticket was not accepted to start, which hides the label rule from the run"
fi

echo "nothing was written"
AFTER="$(mktemp)"
jira_state >"$AFTER"
cmp -s "$BEFORE" "$AFTER" && pass "the mock JIRA holds the same $(jq length "$AFTER") tickets, byte for byte, as before" || fail "the mock JIRA changed: $(diff <(jq -c '.[]' "$BEFORE") <(jq -c '.[]' "$AFTER") | head -3)"
rm -f "$AFTER"

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
