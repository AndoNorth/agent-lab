#!/usr/bin/env bash
# check-ticket-agent.sh
#
# End-to-end check of the ticket-agent system through n8n. It needs the n8n, temporal and
# ticket-agent stacks running and the workflows deployed (./scripts/deploy-workflows.sh).
# It covers the JIRA integration workflows, the LLM integration workflows, the web-facing workflows
# and a run through both human gates (plan approval, MR review), with a rejection and a change request.
#
# The mock LLM is switched to its fixed-reply mode for the checks, so none of them needs Ollama,
# and put back to the mode it was in when the script ends.
#
# Usage:
#   ./scripts/check-ticket-agent.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${INTEGRATION_KEY:?INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"
llm_mode_fixed
trap restore_llm_mode EXIT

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

echo "LLM integration workflows"
TICKET="$(curl -s -X POST "$N8N_URL/webhook/int/jira-get-issue" -H "X-Integration-Key: $INTEGRATION_KEY" -H 'Content-Type: application/json' -d '{"ticket_key":"HOOK-102"}')"
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" '{ticket: $t, feedback: null, max_tokens: 3000}')" "$INTEGRATION_KEY"
check "llm-plan returns a plan, a confidence and usage" 200 '(.plan_md | contains("## Plan")) and .confidence == 0.9 and .usage.input_tokens > 0 and .usage.output_tokens > 0 and (.rate_limit | has("tokens_remaining"))'
PLAN_MD="$(jq -r '.plan_md // empty' <<<"$BODY")"
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" '{ticket: $t, feedback: "too vague", max_tokens: 3000}')" "$INTEGRATION_KEY"
check "llm-plan passes the feedback into the next plan" 200 '(.plan_md | contains("too vague"))'
req POST /webhook/int/llm-implement "$(jq -nc --argjson t "$TICKET" --arg p "$PLAN_MD" '{ticket: $t, plan_md: $p, feedback: null, max_tokens: 9000}')" "$INTEGRATION_KEY"
check "llm-implement returns a summary, files changed, a diff and usage" 200 '(.summary | length) > 0 and .files_changed[0].path == "src/app.py" and .files_changed[0].additions > 0 and (.diff | contains("+++ b/src/app.py")) and .usage.output_tokens > 0'
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" '{ticket: $t, feedback: null, max_tokens: 3000}')"
[ "$STATUS" = "403" ] && pass "llm-plan without an integration key is rejected with 403" || fail "llm-plan without a key returned $STATUS"
set_llm_mode fail
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" '{ticket: $t, feedback: null, max_tokens: 3000}')" "$INTEGRATION_KEY"
check "a failing LLM gives a retryable 500 contract error" 500 '.error.retryable == true and .error.status == 500'
set_llm_mode fixed

# wait_run RUN_ID JQ_FILTER [SECONDS]  ->  polls the run until the filter is true on its view
wait_run() {
  local id="$1" filter="$2" tries="${3:-40}"
  for _ in $(seq 1 "$tries"); do
    req GET "/webhook/run?id=$id"
    [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ] && return 0
    sleep 1
  done
  return 1
}
act() { req POST /webhook/run-action "$(jq -nc --arg id "$RUN_ID" --arg a "$1" --argjson p "${2:-null}" '{run_id: $id, action: $a, payload: $p}')"; }

echo "a run through both gates"
req POST /webhook/runs '{"ticket_key":"HOOK-102","budget_preset":"50k"}'
check "POST /webhook/runs returns 202 and a run id" 202 '.run_id | startswith("run-HOOK-102-")'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "the run stops at the plan gate with the plan and confidence" 200 '.state == "AWAITING_PLAN_APPROVAL" and .gate.kind == "plan" and (.gate.plan_md | contains("## Plan")) and .gate.confidence == 0.9 and .steps[-1].step == "approve_plan" and .steps[-1].status == "waiting"'
FIRST_PLAN="$(jq -r '.gate.plan_md // empty' <<<"$BODY")"
sleep 3
req GET "/webhook/run?id=$RUN_ID"
check "it is still waiting a moment later" 200 '.state == "AWAITING_PLAN_APPROVAL"'
act approve_mr
check "approve_mr at the plan gate is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_PLAN_APPROVAL"'
act reject_plan
check "reject_plan without feedback is a 400" 400 '.error == "invalid_payload"'
act cancel
check "an action this slice does not register is a 400" 400 '.error == "unknown_action"'
req GET "/webhook/run?id=$RUN_ID"
check "the rejected actions left the run unchanged" 200 '.state == "AWAITING_PLAN_APPROVAL" and (.steps | length) == 3'
act reject_plan '{"feedback":"too vague"}'
check "reject_plan with feedback is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL" and ([.steps[] | select(.step == "plan")] | length) == 2' || true
check "the run re-plans as a new iteration with the feedback on it" 200 '[.steps[] | select(.step == "plan") | [.iteration, .feedback]] == [[1, null], [2, "too vague"]]'
check "the new plan differs from the first and answers the feedback" 200 '(.gate.plan_md | contains("too vague"))'
[ "$(jq -r '.gate.plan_md' <<<"$BODY")" != "$FIRST_PLAN" ] && pass "the second plan text is different" || fail "the second plan text equals the first"
act approve_plan
check "approve_plan is accepted" 202 '.state == "RUNNING"'
act approve_plan
check "a repeated approve is a 409 invalid_state" 409 '.error == "invalid_state"'
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
check "the run stops at the MR gate with link, summary, files and commits" 200 '.state == "AWAITING_MR_REVIEW" and .gate.kind == "mr" and (.gate.mr_url | startswith("http")) and (.gate.summary | length) > 0 and (.gate.files_changed | length) > 0 and .gate.commits == 1'
FIRST_MR="$(jq -r '.gate.mr_url // empty' <<<"$BODY")"
act approve_plan
check "approve_plan at the MR gate is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_MR_REVIEW"'
act request_changes '{"feedback":"missing tests"}'
check "request_changes with feedback is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW" and ([.steps[] | select(.step == "review_mr")] | length) == 2' || true
check "the change request re-implements and re-opens as new iterations" 200 '[.steps[] | select(.step == "implement") | [.iteration, .feedback]] == [[1, null], [2, "missing tests"]] and [.steps[] | select(.step == "open_mr") | .iteration] == [1, 2]'
check "the same MR gets a second commit" 200 '.gate.commits == 2 and (.gate.summary | contains("missing tests"))'
[ "$(jq -r '.gate.mr_url' <<<"$BODY")" = "$FIRST_MR" ] && pass "the MR url is unchanged, so there is no second MR" || fail "the MR url changed after the change request"
act approve_mr
check "approve_mr is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "COMPLETED"' || true
check "the run completes after the comment step" 200 '.state == "COMPLETED" and .result.mr_url != null and .gate == null'
check "every step ended done" 200 '[.steps[].step] == ["fetch_ticket","plan","approve_plan","plan","approve_plan","implement","open_mr","review_mr","implement","open_mr","review_mr","comment"] and all(.steps[]; .status == "done")'
check "tokens were counted for both phases, rework included" 200 '.budget.phases.plan.spent > 0 and .budget.phases.implement.spent > 0 and .budget.spent_tokens == (.budget.phases.plan.spent + .budget.phases.implement.spent)'
check "the ticket is on the view" 200 '.ticket.key == "HOOK-102"'
act approve_mr
check "an action on a completed run is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "COMPLETED"'
req POST /webhook/run-action '{"run_id":"run-NOPE-1-aaaaaaaa","action":"approve_plan"}'
check "an action on an unknown run is a 404" 404 '.error == "not_found"'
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
