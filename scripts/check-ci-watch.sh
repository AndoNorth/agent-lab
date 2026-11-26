#!/usr/bin/env bash
# check-ci-watch.sh
#
# End-to-end check of the watch_ci step on the mock GitLab: a merge request whose CI fails is sent back to the
# implement step with the failing checks as feedback, and the run reaches the review gate once CI passes.
# The stack must run a GitLab code host with CI waiting on and a short poll:
#   AIATM_CODEHOST_BACKEND=gitlab AIATM_CI_WAIT_S=120 AIATM_CI_POLL_S=2 AIATM_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
# The mock is reset first, and its new-merge-request pipeline is cleared again when the script ends.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
llm_mode_fixed
cleanup() {
  curl -fs -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/gitlab/new-merge-request-pipeline" -H 'Content-Type: application/json' -d '{"pipeline":null}' >/dev/null || true
  cancel_open_runs || true
  restore_llm_mode
}
trap cleanup EXIT
cancel_open_runs
curl -fs -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null || { echo "could not reset the mock service" >&2; exit 2; }

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
mock() { curl -fs -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/gitlab/$1" -H 'Content-Type: application/json' -d "$2" >/dev/null; }
view() { curl -s "$AIATM_N8N_URL/webhook/run?id=$RUN_ID"; }
act() { curl -s -o /dev/null -X POST "$AIATM_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "$(jq -nc --arg id "$RUN_ID" --arg a "$1" '{run_id: $id, action: $a}')"; }
wait_run() {
  for _ in $(seq 1 "${2:-90}"); do
    [ "$(view | jq -r "$1" 2>/dev/null)" = true ] && return 0
    sleep 1
  done
  return 1
}
expect() { if wait_run "$2" "${3:-90}"; then pass "$1"; else fail "$1 (run is $(view | jq -c '{state, steps: [.steps[] | [.step, .iteration, .status]]}'))"; fi; }

echo "CI fails on the first merge request, then passes after the fix"
mock new-merge-request-pipeline '{"pipeline":"failed"}'
RUN_ID="$(curl -s -X POST "$AIATM_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d '{"ticket_id":"2","budget_preset":"200k"}' | jq -r '.run_id // empty')"
[ -n "$RUN_ID" ] && pass "run started ($RUN_ID)" || { fail "no run id"; exit 1; }
expect "the run stops at the plan gate" '.state == "AWAITING_PLAN_APPROVAL"'
act approve_plan
expect "the failing CI sends the run back to implement as a second iteration" '[.steps[] | select(.step == "implement")] | length == 2'
BRANCH="$(view | jq -r '.mr.branch')"
mock merge-request "$(jq -nc --arg b "$BRANCH" '{branch: $b, pipeline: "success"}')"
expect "the run reaches the review gate once CI passes" '.state == "AWAITING_MR_REVIEW"'
expect "the failure feedback names CI" '[.steps[] | select(.step == "implement" and .iteration == 2) | .feedback] | .[0] | tostring | contains("CI failed")'
expect "the watch ended passing after one fix attempt" '[.steps[] | select(.step == "watch_ci")] | last | (.status == "done" and .detail.ci == "passing" and .detail.fix_attempts == 1)'
expect "the step records the pipeline link the code host gave" '[.steps[] | select(.step == "watch_ci")] | last | .detail.pipeline_url | tostring | contains("/pipelines/")'
expect "the merge request shows both commits" '.mr.commits == 2'
act approve_mr
expect "the run completes" '.state == "COMPLETED"'

echo
[ "$FAILS" = 0 ] && echo "ci watch check: all passed" || { echo "ci watch check: $FAILS failed"; exit 1; }
