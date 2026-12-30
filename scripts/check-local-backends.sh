#!/usr/bin/env bash
# check-local-backends.sh
#
# End-to-end check of the file tracker and the local code host, through n8n and the whole worker path:
#   1. a ticket added to the file by hand shows on the Start page (GET /webhook/tickets)
#   2. a run through both gates ends COMPLETED with the status changed in the file, a comment in it, and an
#      MR record whose branch holds the commit (and the base branch untouched)
# The file is put back as it was found, so the check gives the same answer on a second run. The branch and
# the MR record it leaves are harmless: the next run uses a new branch. A run that did not complete is cancelled
# when the check ends, so a failed check leaves no open run to hold the ticket or stop the next backend switch.
#
# Needs the stack up with both local backends (the mock profile needs no GPU, network or token):
#   SFCT_TRACKER_BACKEND=file SFCT_CODEHOST_BACKEND=local ./scripts/stack.sh mock up
# Run it once per file format to cover both: SFCT_TRACKER_FILE=<path>/tickets.json ./scripts/stack.sh mock up
#
# Usage:
#   ./scripts/check-local-backends.sh [--ticket ID]
#
# Environment (the same names stack.sh takes, so a second copy of the stacks works too):
#   SFCT_N8N_URL, SFCT_STACK_SUFFIX, SFCT_LOCAL_BACKEND_PORT
#   SFCT_TRACKER_FILE   the ticket file on this host, default stacks/ticket-agent/data/tickets/tickets.yaml
#                  (or tickets.json, whichever the stack was started with)

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"

TICKET_ID=HOOK-102
[ "${1:-}" != --ticket ] || TICKET_ID="${2:?--ticket needs an id}"
: "${SFCT_INTEGRATION_KEY:=$(env_file_value SFCT_INTEGRATION_KEY)}"
: "${SFCT_INTEGRATION_KEY:?SFCT_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"
FILE="${SFCT_TRACKER_FILE:-$REPO_ROOT/stacks/ticket-agent/data/tickets/tickets.yaml}"
[ -f "$FILE" ] || { echo "no ticket file at $FILE, set SFCT_TRACKER_FILE" >&2; exit 2; }
BACKEND_URL="http://localhost:${SFCT_LOCAL_BACKEND_PORT:-8300}"
BACKEND_CONTAINER="ticket-agent${SFCT_STACK_SUFFIX:-}-local-backend-1"

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
check() { if [ "$2" = true ]; then pass "$1"; else fail "$1${3:+ ($3)}"; fi; }

api() { curl -s -m 30 "$@"; }
act() { api -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$RUN_ID\",\"action\":\"$1\"}" >/dev/null; }
wait_state() {  # wait_state STATE [SECONDS]
  local s
  for _ in $(seq 1 "${2:-60}"); do
    s="$(api "$SFCT_N8N_URL/webhook/run?id=$RUN_ID" | jq -r '.state // empty')"
    [ "$s" = "$1" ] && return 0
    sleep 1
  done
  return 1
}
# The status of one item and its comment count, read straight from the file in either format.
file_status() {
  if [[ "$FILE" == *.json ]]; then jq -r --arg id "$1" '.tickets[] | select(.id == $id) | .status' "$FILE"
  else awk -v id="$1" '$1 == "-" && $2 == "id:" {cur = $3} cur == id && $1 == "status:" {print $2; exit}' "$FILE"; fi
}

PROFILE="$(api "$SFCT_N8N_URL/webhook/profile")"
[ "$(jq -r '.tracker + "/" + .codehost' <<<"$PROFILE")" = "file/local" ] \
  || { echo "the stack is not running the file tracker and the local code host: $PROFILE" >&2; exit 2; }
echo "local backends check: $FILE, ticket $TICKET_ID"
BACKUP="$(mktemp)"
cp -p "$FILE" "$BACKUP"
# A run that stops short of COMPLETED is still open (a failed run waits for a restart): it holds the ticket, and stack.sh
# refuses the next backend switch while it is open. So the run this check started is cancelled on any exit, and only
# that run, since the stack may be a person's own. The cancel writes the ticket back to ready, so it goes before the file
# is put back.
cleanup() {
  [ -z "${RUN_ID:-}" ] || cancel_run "$RUN_ID" || true
  cat "$BACKUP" >"$FILE"
  rm -f "$BACKUP"
}
trap cleanup EXIT

echo "the Start page"
api "$SFCT_N8N_URL/webhook/tickets" | jq -e --arg id "$TICKET_ID" 'any(.[]; .id == $id)' >/dev/null \
  && pass "the ticket is listed" || fail "the ticket is not listed"
if [[ "$FILE" == *.json ]]; then
  jq '.tickets += [{"id": "HAND-1", "title": "Added by hand", "status": "ready"}]' "$BACKUP" >"$FILE"
else
  printf '  - id: HAND-1\n    title: Added by hand\n    status: ready\n' >>"$FILE"
fi
api "$SFCT_N8N_URL/webhook/tickets" | jq -e 'any(.[]; .id == "HAND-1" and .key == "HAND-1")' >/dev/null \
  && pass "an item added to the file by hand shows on a refresh" || fail "the hand-added item did not show"
cat "$BACKUP" >"$FILE"

GIT=(docker exec "$BACKEND_CONTAINER" git -c 'safe.directory=*' -C /local-git/repo.git)
MAIN_BEFORE="$("${GIT[@]}" rev-parse main)"

echo "a run through both gates"
RUN_ID="$(api -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$TICKET_ID\",\"budget_preset\":\"200k\"}" | jq -r '.run_id // empty')"
[ -n "$RUN_ID" ] || { fail "the run did not start"; exit 1; }
wait_state AWAITING_PLAN_APPROVAL && pass "the run reaches the plan gate" || fail "no plan gate"
check "the ticket is needs-input in the file at the plan gate" "$([ "$(file_status "$TICKET_ID")" = needs-input ] && echo true || echo false)" "$(file_status "$TICKET_ID")"
act approve_plan
wait_state AWAITING_MR_REVIEW && pass "the run reaches the MR gate" || fail "no MR gate"
VIEW="$(api "$SFCT_N8N_URL/webhook/run?id=$RUN_ID")"
BRANCH="$(jq -r '.mr.branch // empty' <<<"$VIEW")"
MR_ID="$(jq -r '.mr.id // empty' <<<"$VIEW")"
check "the MR gate carries a branch, an MR id, a commit and no url" "$(jq -r '.gate.commits == 1 and .gate.mr_url == null and (.mr.branch | startswith("agent/"))' <<<"$VIEW")"
act approve_mr
wait_state COMPLETED && pass "the run completes" || fail "the run did not complete: $(api "$SFCT_N8N_URL/webhook/run?id=$RUN_ID" | jq -c '{state, error}')"

echo "the result"
check "the status changed in the file (done)" "$([ "$(file_status "$TICKET_ID")" = done ] && echo true || echo false)" "$(file_status "$TICKET_ID")"
check "a comment from the run is in the file" "$(grep -qF "run=$RUN_ID kind=result" "$FILE" && echo true || echo false)"
MR="$(api -X POST "$BACKEND_URL/codehost-get-mr" -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" -H 'Content-Type: application/json' -d "{\"mr_id\":\"$MR_ID\"}")"
check "the MR record is open for the branch, with no url" "$(jq -r --arg b "$BRANCH" '.state == "open" and .branch == $b and .url == null and .base == "main"' <<<"$MR")" "$MR"
check "the branch holds the commit, one ahead of main" "$([ "$("${GIT[@]}" rev-list --count "main..$BRANCH" 2>/dev/null)" = 1 ] && echo true || echo false)"
check "the MR head is the branch tip" "$([ "$(jq -r .head_sha <<<"$MR")" = "$("${GIT[@]}" rev-parse "$BRANCH" 2>/dev/null)" ] && echo true || echo false)"
check "the base branch was not touched" "$([ "$("${GIT[@]}" rev-parse main)" = "$MAIN_BEFORE" ] && echo true || echo false)"

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
