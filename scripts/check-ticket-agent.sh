#!/usr/bin/env bash
# check-ticket-agent.sh
#
# End-to-end check of the ticket-agent system through n8n. It needs the n8n, temporal and
# ticket-agent stacks running and the workflows deployed (./scripts/deploy-workflows.sh).
# Slice 1 covers the JIRA integration workflows, the web-facing workflows and a full run.
#
# Usage:
#   ./scripts/check-ticket-agent.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${INTEGRATION_KEY:?INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"

FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

# req METHOD PATH [JSON] [KEY]  ->  sets STATUS and BODY
req() {
  local method="$1" path="$2" data="${3:-}" key="${4:-}" out
  local args=(-s -w $'\n%{http_code}' -X "$method" "$N8N_URL$path" -H 'Content-Type: application/json')
  [ -n "$data" ] && args+=(-d "$data")
  [ -n "$key" ] && args+=(-H "X-Integration-Key: $key")
  out="$(curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

# check DESCRIPTION JQ_FILTER  (true when STATUS matches EXPECTED_STATUS and the filter is true on BODY)
check() {
  local desc="$1" expected="$2" filter="${3:-true}"
  if [ "$STATUS" = "$expected" ] && [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ]; then
    pass "$desc"
  else
    fail "$desc (status $STATUS, body: ${BODY:0:200})"
  fi
}

echo "ticket-agent check against $N8N_URL"

echo "integration workflows"
req POST /webhook/int/jira-get-issue '{"ticket_key":"HOOK-102"}' "$INTEGRATION_KEY"
check "jira-get-issue returns a flat ticket" 200 '.key == "HOOK-102" and (.description | contains("HMAC")) and (.acceptance_criteria | length) > 0 and .type == "Story"'
req POST /webhook/int/jira-get-issue '{"ticket_key":"BUG-404"}' "$INTEGRATION_KEY"
check "a ticket without acceptance criteria maps to an empty list" 200 '.acceptance_criteria == []'
req POST /webhook/int/jira-get-issue '{"ticket_key":"NOPE-1"}' "$INTEGRATION_KEY"
check "an unknown ticket gives a non-retryable 404 contract error" 404 '.error.retryable == false and .error.status == 404'
req POST /webhook/int/jira-get-issue '{"ticket_key":"../admin"}' "$INTEGRATION_KEY"
[ "$STATUS" != "200" ] && pass "a path-traversal key is not served (status $STATUS)" || fail "a path-traversal key returned 200"
req POST /webhook/int/jira-get-issue '{"ticket_key":"HOOK-102"}'
[ "$STATUS" = "403" ] && pass "no integration key is rejected with 403" || fail "no key returned $STATUS"
req POST /webhook/int/jira-get-issue '{"ticket_key":"HOOK-102"}' "wrong"
[ "$STATUS" = "403" ] && pass "a wrong integration key is rejected with 403" || fail "wrong key returned $STATUS"
req POST /webhook/int/jira-search '{}' "$INTEGRATION_KEY"
check "jira-search lists the 16 seeded tickets" 200 'length == 16 and (["key", "summary", "type", "priority", "labels", "project"] - (.[0] | keys)) == []'
req POST /webhook/int/jira-search '{"jql":"project = BUG"}' "$INTEGRATION_KEY"
check "jira-search filters by project" 200 'length == 4 and all(.[]; .project == "BUG")'

echo "web-facing workflows"
req GET /webhook/tickets
check "GET /webhook/tickets lists 16 tickets" 200 'length == 16'
req POST /webhook/runs '{"ticket_key":"hook-102","budget_preset":"50k"}'
check "a lowercase ticket key is a 400" 400 '.error == "invalid ticket_key"'
req POST /webhook/runs '{"ticket_key":"HOOK-102","budget_preset":"25K"}'
check "an unknown preset is a 400" 400 '.error == "invalid budget_preset"'
req GET "/webhook/run?id=run-NOPE-1-aaaaaaaa"
check "an unknown run is a 404" 404 '.error == "not_found"'

echo "a full run"
req POST /webhook/runs '{"ticket_key":"HOOK-102","budget_preset":"50k"}'
check "POST /webhook/runs returns 202 and a run id" 202 '.run_id | startswith("run-HOOK-102-")'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
STATE=""
for _ in $(seq 1 60); do
  req GET "/webhook/run?id=$RUN_ID"
  STATE="$(jq -r '.state // empty' <<<"$BODY")"
  [ "$STATE" = "COMPLETED" ] || [ "$STATE" = "FAILED" ] && break
  sleep 1
done
check "the run completes" 200 '.state == "COMPLETED" and .result.mr_url != null'
check "all five steps are done" 200 '[.steps[].step] == ["fetch_ticket","plan","implement","open_mr","comment"] and all(.steps[]; .status == "done")'
check "tokens were counted per phase" 200 '.budget.spent_tokens == 5500 and .budget.phases.plan.spent == 1500 and .budget.phases.implement.spent == 4000'
check "the ticket is on the view" 200 '.ticket.key == "HOOK-102"'
req GET /webhook/runs
if jq -e --arg id "$RUN_ID" 'any(.[]; .run_id == $id)' <<<"$BODY" >/dev/null; then pass "the run is in the list"; else fail "the run is missing from the list: ${BODY:0:200}"; fi

echo "a run that fails"
req POST /webhook/runs '{"ticket_key":"NOPE-1","budget_preset":"25k"}'
BAD_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
echo "  (an unknown ticket fails fast; this takes a few seconds)"
for _ in $(seq 1 30); do
  req GET "/webhook/run?id=$BAD_ID"
  [ "$(jq -r '.state // empty' <<<"$BODY")" = "FAILED" ] && break
  sleep 1
done
check "an unknown ticket ends FAILED with a readable error" 200 '.state == "FAILED" and .error.step == "fetch_ticket" and (.error.message | length) > 0'

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
