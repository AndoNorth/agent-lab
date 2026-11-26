#!/usr/bin/env bash
# check-ci-watch.sh
#
# End-to-end check of the watch_ci step on the mock GitHub or GitLab (whichever AIATM_CODEHOST_BACKEND names, github when unset): a merge request whose CI fails is sent back to the
# implement step with the failing checks as feedback, and the run reaches the review gate once CI passes.
# The stack must run with CI waiting on and a short poll, on the same code host:
#   AIATM_CODEHOST_BACKEND=gitlab AIATM_CI_WAIT_S=120 AIATM_CI_POLL_S=2 AIATM_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
# The mock is reset first, and the CI it was told to report is cleared again when the script ends.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
llm_mode_fixed
CODEHOST="${AIATM_CODEHOST_BACKEND:-github}"
# ci_default failed|none: the CI every new merge request starts with. ci_for BRANCH success: the CI of one branch.
ci_default() {
  case "$CODEHOST" in
    gitlab)
      mock gitlab new-merge-request-pipeline "$([ "$1" = failed ] && echo '{"pipeline":"failed"}' || echo '{"pipeline":null}')"
      mock gitlab pipeline-jobs "$([ "$1" = failed ] && echo '{"jobs":[{"name":"build","status":"failed","failure_reason":"script_failure"},{"name":"lint","status":"success"}]}' || echo '{"jobs":[]}')" ;;
    github) mock github check-runs "$([ "$1" = failed ] && echo '{"runs":[{"name":"build","status":"completed","conclusion":"failure","summary":"error TS2304: cannot find name widget in app.ts"},{"name":"lint","status":"completed","conclusion":"success"}]}' || echo '{"runs":[]}')" ;;
  esac
}
ci_for() {
  case "$CODEHOST" in
    gitlab)
      mock gitlab merge-request "$(jq -nc --arg b "$1" '{branch: $b, pipeline: "success"}')"
      mock gitlab pipeline-jobs "$(jq -nc --arg b "$1" '{branch: $b, jobs: [{name: "build", status: "success"}, {name: "lint", status: "success"}]}')" ;;
    github) mock github check-runs "$(jq -nc --arg b "$1" '{branch: $b, runs: [{name: "build", status: "completed", conclusion: "success"}, {name: "lint", status: "completed", conclusion: "success"}]}')" ;;
  esac
}
cleanup() {
  ci_default none || true
  cancel_open_runs || true
  restore_llm_mode
}
trap cleanup EXIT
cancel_open_runs
curl -fs -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null || { echo "could not reset the mock service" >&2; exit 2; }

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
mock() { curl -fs -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/$1/$2" -H 'Content-Type: application/json' -d "$3" >/dev/null; }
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
ci_default failed
RUN_ID="$(curl -s -X POST "$AIATM_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d '{"ticket_id":"2","budget_preset":"200k"}' | jq -r '.run_id // empty')"
[ -n "$RUN_ID" ] && pass "run started ($RUN_ID)" || { fail "no run id"; exit 1; }
expect "the run stops at the plan gate" '.state == "AWAITING_PLAN_APPROVAL"'
act approve_plan
expect "the failing CI sends the run back to implement as a second iteration" '[.steps[] | select(.step == "implement")] | length == 2'
BRANCH="$(view | jq -r '.mr.branch')"
ci_for "$BRANCH"
expect "the run reaches the review gate once CI passes" '.state == "AWAITING_MR_REVIEW"'
expect "the failure feedback names CI" '[.steps[] | select(.step == "implement" and .iteration == 2) | .feedback] | .[0] | tostring | contains("CI failed")'
SAID="$([ "$CODEHOST" = gitlab ] && echo script_failure || echo "cannot find name widget")"
expect "the failing check's own reason reaches the agent" '[.steps[] | select(.step == "implement" and .iteration == 2) | .feedback] | .[0] | tostring | contains("'"$SAID"'")'
expect "the first look names the checks" '[.steps[] | select(.step == "watch_ci")] | first | [.detail.checks[] | [.name, .state]] == [["build", "failing"], ["lint", "passing"]]'
expect "the watch ended passing after one fix attempt" '[.steps[] | select(.step == "watch_ci")] | last | (.status == "done" and .detail.ci == "passing" and .detail.fix_attempts == 1)'
expect "the step records the pipeline link the code host gave" '[.steps[] | select(.step == "watch_ci")] | last | .detail.pipeline_url | tostring | startswith("http")'
expect "the merge request shows both commits" '.mr.commits == 2'
act approve_mr
expect "the run completes" '.state == "COMPLETED"'

echo
[ "$FAILS" = 0 ] && echo "ci watch check: all passed" || { echo "ci watch check: $FAILS failed"; exit 1; }
