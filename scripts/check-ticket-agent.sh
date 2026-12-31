#!/usr/bin/env bash
# check-ticket-agent.sh
#
# End-to-end check of the ticket-agent system through n8n, on the mock profile. It needs the three
# stacks up (./scripts/stack.sh mock up) and covers the web-facing workflows, the plan call, and a run
# through both human gates (plan approval, MR review) with a rejection and a change request, the tool-call trace of the implement step, and cancelling a run. The run
# opens a pull request on the mock GitHub (or a merge request on the mock GitLab, see below), pushes a branch to the bare repo with the canned `fake`
# edit, labels the ticket as it goes, and the Tracker and MR check (run-sync) agrees with it at the end.
# It also covers the clarifying questions: the vague BUG-404 stops at AWAITING_ANSWER, survives a worker
# restart, and plans with the answers, and a model that keeps asking is stopped by the round cap.
# A failed run waits for restart or cancel: an outage on the pull request fails one at Open MR, and a restart carries it
# to completion without repeating a done step.
# The port operations themselves are checked by scripts/check-ports.sh.
#
# It expects the backends the stack runs, which it reads from SFCT_TRACKER_BACKEND and SFCT_CODEHOST_BACKEND (github
# when unset), so bring the stack up with the same values: SFCT_CODEHOST_BACKEND=gitlab runs this check as a mixed run
# (GitHub tracker, GitLab code host), and adds the checks of the merge request on GitLab: one merge request after a change
# request, one rework note, and the pipeline status that the Tracker and MR check shows as ci.
#
# A run counts against the hourly run-start cap (SFCT_RATE_CAP_PER_HOUR, 5 by default), and this script starts more than
# that, so bring the stack up with the cap raised: SFCT_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
# The mock tracker is reset to its seeds first. The mock LLM is switched to its fixed-reply mode for the
# checks, so none of them needs Ollama, and put back to the mode it was in when the script ends.
#
# Usage:
#   ./scripts/check-ticket-agent.sh
#   SFCT_N8N_URL=http://localhost:15678 SFCT_MOCK_ADMIN_DIRECT_URL=http://localhost:18000/_admin ./scripts/check-ticket-agent.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${SFCT_INTEGRATION_KEY:?SFCT_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"
llm_mode_fixed
# Nothing an earlier script left open may hold a ticket here, and nothing this one starts may outlive it.
cleanup() { cancel_open_runs || true; restore_llm_mode; }
trap cleanup EXIT
cancel_open_runs
SFCT_GATEWAY_DIRECT_URL="${SFCT_GATEWAY_DIRECT_URL:-http://localhost:8400}"
# Start from the seeded mock tracker, so the check gives the same answer on a second run.
curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null || { echo "could not reset the mock service at $SFCT_MOCK_ADMIN_DIRECT_URL" >&2; exit 2; }
# The seeded ticket the run works on: mock issue 2, "Sign webhook payloads", which has a canned patch.
TICKET_ID=2
WANT_TRACKER="${SFCT_TRACKER_BACKEND:-github}"
WANT_CODEHOST="${SFCT_CODEHOST_BACKEND:-github}"

FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

# req METHOD PATH [JSON] [KEY]  ->  sets STATUS and BODY
req() {
  local method="$1" path="$2" data="${3:-}" key="${4:-}" out
  local args=(-s -w $'\n%{http_code}' -X "$method" "$SFCT_N8N_URL$path" -H 'Content-Type: application/json')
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

echo "ticket-agent check against $SFCT_N8N_URL"

echo "web-facing workflows"
req GET /webhook/profile
check "profile reports the mock profile and its providers" 200 '.profile == "mock" and .tracker == "'"$WANT_TRACKER"'" and .codehost == "'"$WANT_CODEHOST"'" and .harness == "fake" and .model_plan == "mock/fixed"'
req GET /webhook/tickets
check "GET /webhook/tickets lists the 16 ready issues as summaries" 200 'length == 16 and all(.[]; has("id") and has("key") and has("title") and (has("body") | not))'
req POST /webhook/runs '{"ticket_id":"a/b","budget_preset":"200k"}'
check "a ticket id with a slash is a 400" 400 '.error == "invalid ticket_id"'
req POST /webhook/runs '{"ticket_id":"2","budget_preset":"100K"}'
check "an unknown preset is a 400" 400 '.error == "invalid budget_preset"'
req GET "/webhook/run?id=run-NOPE-aaaaaaaa"
check "an unknown run is a 404" 404 '.error == "not_found"'
req GET "/webhook/run-sync?id=run-NOPE-aaaaaaaa"
check "run-sync on an unknown run is a 404" 404 '.error == "not_found"'

echo "plan call"
# Every model call goes through the inference gateway, which refuses a job that has no token allowance.
curl -fs -X PUT "$SFCT_GATEWAY_DIRECT_URL/runs/run-2-aaaaaaaa/allowance" -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" -H 'Content-Type: application/json' \
  -d '{"job_id":"run-2-aaaaaaaa-plan-1","tokens":1000000}' >/dev/null || { echo "could not set an allowance at $SFCT_GATEWAY_DIRECT_URL" >&2; exit 2; }
TICKET="$(curl -s -X POST "$SFCT_N8N_URL/webhook/int/tracker-get-issue" -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$TICKET_ID\"}")"
DIGEST="$(curl -s -X POST "$SFCT_N8N_URL/webhook/int/codehost-get-digest" -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" -H 'Content-Type: application/json' -d '{"hint_paths":["src/acme/webhooks.py"]}')"
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" --argjson d "$DIGEST" '{run_id: "run-2-aaaaaaaa", job_id: "run-2-aaaaaaaa-plan-1", ticket: $t, digest: $d, feedback: null, max_tokens: 3000}')" "$SFCT_INTEGRATION_KEY"
check "llm-plan returns a plan, a confidence and usage with the model" 200 '.outcome == "plan" and (.plan_md | contains("## Plan")) and .confidence == 0.9 and .usage.input_tokens > 0 and .usage.output_tokens > 0 and .usage.model == "mock/fixed"'
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" --argjson d "$DIGEST" '{run_id: "run-2-aaaaaaaa", job_id: "run-2-aaaaaaaa-plan-1", ticket: $t, digest: $d, feedback: "too vague", max_tokens: 3000}')" "$SFCT_INTEGRATION_KEY"
check "llm-plan passes the feedback into the next plan" 200 '(.plan_md | contains("too vague"))'
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" --argjson d "$DIGEST" '{run_id: "run-2-aaaaaaaa", job_id: "run-2-aaaaaaaa-plan-1", ticket: $t, digest: $d, feedback: null, max_tokens: 3000}')"
[ "$STATUS" = "403" ] && pass "llm-plan without an integration key is rejected with 403" || fail "llm-plan without a key returned $STATUS"
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" --argjson d "$DIGEST" '{run_id: "run-2-aaaaaaaa", job_id: "run-2-aaaaaaaa-plan-1", ticket: $t, digest: $d, feedback: null, answers: [{question: "Which step?", answer: "the payment"}], allow_questions: true, max_tokens: 3000}')" "$SFCT_INTEGRATION_KEY"
check "llm-plan puts the answers into the prompt, and the plan reflects them" 200 '.outcome == "plan" and (.plan_md | contains("the payment"))'
set_llm_mode fail
req POST /webhook/int/llm-plan "$(jq -nc --argjson t "$TICKET" --argjson d "$DIGEST" '{run_id: "run-2-aaaaaaaa", job_id: "run-2-aaaaaaaa-plan-1", ticket: $t, digest: $d, feedback: null, max_tokens: 3000}')" "$SFCT_INTEGRATION_KEY"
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
req POST /webhook/runs "{\"ticket_id\":\"$TICKET_ID\",\"budget_preset\":\"200k\"}"
check "POST /webhook/runs returns 202 and a run id" 202 '.run_id | startswith("run-2-")'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "the run stops at the plan gate with the plan and confidence" 200 '.state == "AWAITING_PLAN_APPROVAL" and .gate.kind == "plan" and (.gate.plan_md | contains("## Plan")) and .gate.confidence == 0.9 and .steps[-1].step == "approve_plan" and .steps[-1].status == "waiting"'
FIRST_PLAN="$(jq -r '.gate.plan_md // empty' <<<"$BODY")"
req POST /webhook/runs "{\"ticket_id\":\"$TICKET_ID\",\"budget_preset\":\"200k\"}"
check "a second run on the same ticket is a 409 ticket_busy naming the running one" 409 ".error == \"ticket_busy\" and .run_id == \"$RUN_ID\""
req GET "/webhook/run-sync?id=$RUN_ID"
check "at the plan gate the ticket is needs-input and in sync" 200 '.in_sync == true and .tracker.status == "needs-input" and .tracker.expected == "needs-input" and .mr == null'
req GET "/webhook/run?id=$RUN_ID"
sleep 3
req GET "/webhook/run?id=$RUN_ID"
check "it is still waiting a moment later" 200 '.state == "AWAITING_PLAN_APPROVAL"'
act approve_mr
check "approve_mr at the plan gate is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_PLAN_APPROVAL"'
act reject_plan
check "reject_plan without feedback is a 400" 400 '.error == "invalid_payload"'
act pause
check "pause at a gate is a 409 invalid_state, it only applies while the run is working" 409 '.error == "invalid_state" and .state == "AWAITING_PLAN_APPROVAL"'
act explode
check "an action nobody registered is a 400" 400 '.error == "unknown_action"'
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
check "the run stops at the MR gate with link, summary, files and commits" 200 '.state == "AWAITING_MR_REVIEW" and .gate.kind == "mr" and (.gate.mr_url | startswith("http")) and (.gate.summary | length) > 0 and (.gate.files_changed | length) > 0 and .gate.commits == 1 and .mr.branch == ("agent/2-" + (.run_id[-8:])) and .ticket.key == "#2"'
FIRST_MR="$(jq -r '.gate.mr_url // empty' <<<"$BODY")"
req GET "/webhook/run-sync?id=$RUN_ID"
check "at the MR gate the ticket is in-review, the pull request is open, and both are in sync" 200 '.in_sync == true and .tracker.status == "in-review" and .mr.state == "open" and .mr.in_sync == true'
req POST /webhook/run-sync "{\"run_id\":\"$RUN_ID\"}"
check "Reapply status answers with the same shape" 200 '.in_sync == true and (.checked_at | length) > 0'
req GET "/webhook/run?id=$RUN_ID"
act approve_plan
check "approve_plan at the MR gate is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_MR_REVIEW"'
act request_changes '{"feedback":"missing tests"}'
check "request_changes with feedback is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW" and ([.steps[] | select(.step == "review_mr")] | length) == 2' || true
check "the change request re-implements and re-opens as new iterations" 200 '[.steps[] | select(.step == "implement") | [.iteration, .feedback]] == [[1, null], [2, "missing tests"]] and [.steps[] | select(.step == "open_mr") | .iteration] == [1, 2]'
check "the same MR gets a second commit" 200 '.gate.commits == 2 and (.gate.summary | contains("missing tests"))'
[ "$(jq -r '.gate.mr_url' <<<"$BODY")" = "$FIRST_MR" ] && pass "the MR url is unchanged, so there is no second MR" || fail "the MR url changed after the change request"
if [ "$WANT_CODEHOST" = gitlab ]; then
  # What GitLab holds, read straight from the mock, and what the strip shows of it. The merge request has had two
  # commits and one change request, and the rework comment is a note found again by its marker.
  MR_BRANCH="$(jq -r '.mr.branch' <<<"$BODY")"
  GITLAB_API="${SFCT_MOCK_ADMIN_DIRECT_URL%/_admin}/gitlab/api/v4/projects/mock%2Fsandbox"
  gitlab() { curl -s -H 'PRIVATE-TOKEN: mock-token-not-a-secret' "$GITLAB_API/$1"; }
  GL_MRS="$(gitlab "merge_requests?source_branch=$MR_BRANCH&state=all")"
  if [ "$(jq 'length' <<<"$GL_MRS")" = 1 ] && [ "$(jq -r '.[0].state' <<<"$GL_MRS")" = opened ]; then pass "GitLab holds the one open merge request for the branch"; else fail "GitLab holds ${GL_MRS:0:200}"; fi
  GL_NOTES="$(gitlab "merge_requests/$(jq -r '.[0].iid' <<<"$GL_MRS")/notes")"
  if [ "$(jq 'length' <<<"$GL_NOTES")" = 1 ] && jq -e '.[0].body | contains("Rework 1")' <<<"$GL_NOTES" >/dev/null; then pass "GitLab holds the one rework note, updated in place"; else fail "the notes on GitLab are ${GL_NOTES:0:200}"; fi
  for pair in success:passing failed:failing running:pending; do
    curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/gitlab/merge-request" -H 'Content-Type: application/json' -d "{\"branch\":\"$MR_BRANCH\",\"pipeline\":\"${pair%%:*}\"}" >/dev/null
    req GET "/webhook/run-sync?id=$RUN_ID"
    check "a ${pair%%:*} pipeline shows as ci ${pair##*:} in the Tracker and MR check, with the merge request open and in sync" 200 '.in_sync == true and .mr.state == "open" and .mr.ci == "'"${pair##*:}"'"'
  done
  curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/gitlab/merge-request" -H 'Content-Type: application/json' -d "{\"branch\":\"$MR_BRANCH\",\"pipeline\":null}" >/dev/null
  req GET "/webhook/run-sync?id=$RUN_ID"
  check "with no pipeline the Tracker and MR check has no ci" 200 '.in_sync == true and (.mr | has("ci") | not)'
fi
act approve_mr
check "approve_mr is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "COMPLETED"' || true
check "the run completes after the comment step" 200 '.state == "COMPLETED" and .result.mr_url != null and .gate == null'
check "the run view names the default pipeline and its seven steps" 200 '.pipeline.id == "default" and (.pipeline.steps | length) == 7'
check "every step ended done" 200 '[.steps[].step] == ["fetch_ticket","plan","approve_plan","plan","approve_plan","implement","open_mr","review_mr","implement","open_mr","review_mr","comment"] and all(.steps[]; .status == "done")'
check "plan tokens were counted, re-plan included, and the total adds up (the fake harness uses no model)" 200 '.budget.phases.plan.spent > 0 and .budget.spent_tokens == (.budget.phases.plan.spent + .budget.phases.implement.spent)'
check "each step says which model ran, and the implement step names its agent job and counts its tool calls" 200 '(.steps[] | select(.step == "plan" and .iteration == 1) | .detail.model) == "mock/fixed" and (.steps[] | select(.step == "implement" and .iteration == 1) | .detail.job_id | endswith("-implement-1")) and (.steps[] | select(.step == "implement" and .iteration == 1) | .detail.tool_calls) > 0'
req GET "/webhook/run-trace?id=$RUN_ID&step=implement&iteration=1"
check "the implement step has a tool-call trace of neutral entries" 200 '(.entries | length) > 0 and all(.entries[]; has("seq") and has("kind") and has("summary")) and any(.entries[]; .kind == "tool_call")'
req GET "/webhook/run-trace?id=$RUN_ID&step=plan&iteration=1"
check "a step that ran no agent has an empty trace" 200 '.entries == []'
req GET "/webhook/run-trace?id=run-NOPE-aaaaaaaa"
check "the trace of an unknown run is a 404" 404 '.error == "not_found"'
req GET "/webhook/run-artifact?id=$RUN_ID"
check "a run with no stage artifacts lists only its run record, through the n8n route" 200 '.run_id != null and all(.artifacts[]; .name == "run.json")'
req GET "/webhook/run-artifact?id=run-NOPE-aaaaaaaa"
check "the artifacts of an unknown run are a 404" 404 '.error == "not_found"'
req GET "/webhook/run?id=$RUN_ID"
check "the ticket and pull request are on the view" 200 '.ticket.id == "2" and .ticket.key == "#2" and .mr.url != null and .mr.commits == 2 and .warnings == []'
req GET "/webhook/run-sync?id=$RUN_ID"
check "after approval the ticket is done and still in sync" 200 '.in_sync == true and .tracker.status == "done"'
act approve_mr
check "an action on a completed run is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "COMPLETED"'
req POST /webhook/run-action '{"run_id":"run-NOPE-aaaaaaaa","action":"approve_plan"}'
check "an action on an unknown run is a 404" 404 '.error == "not_found"'
req GET /webhook/runs
if jq -e --arg id "$RUN_ID" 'any(.[]; .run_id == $id)' <<<"$BODY" >/dev/null; then pass "the run is in the list"; else fail "the run is missing from the list: ${BODY:0:200}"; fi

echo "cancelling a run"
req POST /webhook/runs '{"ticket_id":"3","budget_preset":"100k"}'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
act cancel
check "cancel at the plan gate is accepted and the run is CANCELLED at once" 202 '.state == "CANCELLED"'
wait_run "$RUN_ID" '.state == "CANCELLED" and .steps[-1].status == "failed"' || true
check "the cancelled run has no gate and no error, and its open step is closed as cancelled" 200 '.state == "CANCELLED" and .gate == null and .error == null and .steps[-1].last_error == "Cancelled"'
for _ in $(seq 1 20); do
  req POST /webhook/int/tracker-get-issue '{"ticket_id":"3"}' "$SFCT_INTEGRATION_KEY"
  [ "$(jq -r '.status // empty' <<<"$BODY")" = "ready" ] && break
  sleep 1
done
check "the ticket is back to ready, so it can be run again" 200 '.status == "ready"'
act cancel
check "cancelling a cancelled run is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "CANCELLED"'

# The vague ticket, found by its title. Its sim:ambiguous label makes the mock LLM ask before it plans.
VAGUE_ID="$(curl -s "$SFCT_N8N_URL/webhook/tickets" | jq -r '.[] | select(.title | startswith("BUG-404")) | .id')"
[ -n "$VAGUE_ID" ] || { echo "no BUG-404 among the mock tickets" >&2; exit 2; }
# answer_with TEXT  ->  answers every question of the run's gate with the same text
answer_with() { act answer "$(jq -c --arg t "$1" '{answers: [.gate.questions[] | {id, text: $t}]}' <<<"$BODY")"; }

echo "clarifying questions"
curl -fs -X PUT "$SFCT_GATEWAY_DIRECT_URL/runs/run-q-aaaaaaaa/allowance" -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" -H 'Content-Type: application/json' \
  -d '{"job_id":"run-q-aaaaaaaa-plan-1","tokens":1000000}' >/dev/null || { echo "could not set an allowance at $SFCT_GATEWAY_DIRECT_URL" >&2; exit 2; }
req POST /webhook/int/llm-plan "$(jq -nc --argjson d "$DIGEST" --arg id "$VAGUE_ID" '{run_id: "run-q-aaaaaaaa", job_id: "run-q-aaaaaaaa-plan-1", ticket: {key: "BUG-404", title: "Fix the flaky thing in checkout", body: "Checkout sometimes fails.", labels: ["sim:ambiguous"], acceptance_criteria: []}, digest: $d, feedback: null, allow_questions: true, max_tokens: 3000}')" "$SFCT_INTEGRATION_KEY"
check "llm-plan returns numbered questions with ids for the vague ticket" 200 '.outcome == "questions" and (.questions | length) == 3 and .questions[0].id == "q1" and (.questions[0].text | length) > 0 and .plan_md == null and .usage.output_tokens > 0'
req POST /webhook/int/llm-plan "$(jq -nc --argjson d "$DIGEST" '{run_id: "run-q-aaaaaaaa", job_id: "run-q-aaaaaaaa-plan-1", ticket: {key: "BUG-404", title: "Fix the flaky thing in checkout", body: "Checkout sometimes fails.", labels: ["sim:ambiguous"], acceptance_criteria: []}, digest: $d, feedback: null, answers: [{question: "Which step?", answer: "the payment"}], allow_questions: true, max_tokens: 3000}')" "$SFCT_INTEGRATION_KEY"
check "llm-plan plans once the questions are answered" 200 '.outcome == "plan" and (.plan_md | contains("the payment"))'

req POST /webhook/runs "{\"ticket_id\":\"$VAGUE_ID\",\"budget_preset\":\"200k\"}"
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_ANSWER"' || true
check "the vague ticket stops with questions instead of a plan" 200 '.state == "AWAITING_ANSWER" and .gate.kind == "questions" and .gate.asked_by == "plan" and .gate.round == 1 and (.gate.questions | length) == 3 and ([.steps[].step] == ["fetch_ticket","plan","answer"]) and .steps[-1].status == "waiting" and .budget.phases.plan.spent > 0'
ASKED="$(jq -c '.gate' <<<"$BODY")"
req GET "/webhook/run-sync?id=$RUN_ID"
check "while it waits for answers the ticket is needs-input and in sync" 200 '.in_sync == true and .tracker.status == "needs-input"'
act approve_plan
check "approve_plan while it waits for answers is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_ANSWER"'
act answer '{"answers":[{"id":"q1","text":"the payment"}]}'
check "an answer for only some of the questions is a 400" 400 '.error == "invalid_payload"'
act answer '{"answers":[{"id":"q1","text":"a"},{"id":"q2","text":"b"},{"id":"q9","text":"c"}]}'
check "an answer for an unknown question is a 400" 400 '.error == "invalid_payload"'
act answer '{"answers":[{"id":"q1","text":"a"},{"id":"q2","text":""},{"id":"q3","text":"c"}]}'
check "an empty answer is a 400" 400 '.error == "invalid_payload"'
WORKER="$(docker ps -q --filter "label=com.docker.compose.project=ticket-agent${SFCT_STACK_SUFFIX:-}" --filter "label=com.docker.compose.service=worker")"
if [ -n "$WORKER" ]; then
  docker restart "$WORKER" >/dev/null
  echo "  (worker restarted; waiting for it to poll again)"
  sleep 3
  wait_run "$RUN_ID" '.state == "AWAITING_ANSWER"' 60 || true
  check "the run is still waiting with the same questions after a worker restart" 200 ".state == \"AWAITING_ANSWER\" and .gate == $ASKED"
else
  echo "  SKIP  no ticket-agent worker container found, so the restart check is skipped"
fi
answer_with "Use your best judgement."
check "answering is accepted" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "the plan reflects the answers, and its step row carries them" 200 '(.gate.plan_md | contains("Use your best judgement.")) and ([.steps[] | select(.step == "plan")] | length) == 2 and (.steps[] | select(.step == "plan" and .iteration == 2) | .answers | length) == 3 and ([.steps[].step] == ["fetch_ticket","plan","answer","plan","approve_plan"])'
act approve_plan
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
act approve_mr
wait_run "$RUN_ID" '.state == "COMPLETED"' || true
check "the run goes on to completion" 200 '.state == "COMPLETED" and .result.mr_url != null'
req GET "/webhook/run-sync?id=$RUN_ID"
check "and the ticket is done and in sync" 200 '.in_sync == true and .tracker.status == "done"'

# finish_run  ->  approves both gates of the run in RUN_ID and waits for it to complete
finish_run() {
  act approve_plan
  wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
  act approve_mr
  wait_run "$RUN_ID" '.state == "COMPLETED"' || true
}

# Not a sim:large ticket (3, 5, 9), whose first implement job stops at the allowance by design and never reaches the MR gate.
set_llm_mode ask
req POST /webhook/runs '{"ticket_id":"6","budget_preset":"200k"}'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_ANSWER" and .gate.round == 1' || true
answer_with "one"
wait_run "$RUN_ID" '.state == "AWAITING_ANSWER" and .gate.round == 2' || true
answer_with "two"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "after two rounds the round cap forces a plan that states its assumptions" 200 '([.steps[] | select(.step == "answer")] | length) == 2 and (.gate.plan_md | contains("Assumption:")) and .gate.confidence == 0.9 and (.gate.plan_md | contains("one; one; one; two; two"))'
finish_run
check "and that run completes" 200 '.state == "COMPLETED"'

set_llm_mode ask-always
req POST /webhook/runs '{"ticket_id":"4","budget_preset":"200k"}'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_ANSWER" and .gate.round == 1' || true
answer_with "one"
wait_run "$RUN_ID" '.state == "AWAITING_ANSWER" and .gate.round == 2' || true
answer_with "two"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "a model that ignores the protocol still yields a plan, flagged with a low confidence" 200 '.gate.confidence == 0.2 and (.gate.plan_md | contains("Which payment provider")) and ([.steps[] | select(.step == "answer")] | length) == 2'
finish_run
check "and that run completes" 200 '.state == "COMPLETED"'
set_llm_mode fixed

echo "a flaky merge request step"
# Mock issue 8, BILL-204, carries sim:flaky-mr: the first pull request call for its branch answers 500 and the retry
# opens it. The retry waits the 3 s of the integration retry policy, so the Open MR step cannot take less than that.
req POST /webhook/runs '{"ticket_id":"8","budget_preset":"200k"}'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
act approve_plan
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
check "a one-shot 500 on the pull request is retried, and the run reaches the MR gate with its pull request" 200 '.state == "AWAITING_MR_REVIEW" and .gate.kind == "mr" and ([.steps[] | select(.step == "open_mr")][0].duration_ms >= 3000) and (.mr.id | length) > 0'
req GET /webhook/runs
check "the run list finds that run waiting at its gate" 200 "any(.[]; .run_id == \"$RUN_ID\" and .state == \"AWAITING_MR_REVIEW\" and (.spent_tokens | type) == \"number\")"
act approve_mr
wait_run "$RUN_ID" '.state == "COMPLETED"' || true
check "and that run completes" 200 '.state == "COMPLETED"'

echo "restart from the failed step"
# A pull request outage that outlasts the five attempts fails the run at Open MR. The run then waits, holds its ticket,
# and takes only restart and cancel. Once the outage is cleared a restart runs Open MR again and nothing before it.
req POST /webhook/runs '{"ticket_id":"7","budget_preset":"200k"}'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
req POST /webhook/dev/failures '{"target":"codehost","mode":"503","until_cleared":true}'
act approve_plan
echo "  (an outage that lasts every attempt takes about a minute)"
wait_run "$RUN_ID" '.state == "FAILED"' 120 || true
check "an outage on the pull request fails the run at Open MR and nothing is waiting on a gate" 200 '.state == "FAILED" and .error.step == "open_mr" and .gate == null and ([.steps[] | select(.step == "open_mr")][0].status == "failed")'
req POST /webhook/runs '{"ticket_id":"7","budget_preset":"200k"}'
check "a failed run still holds its ticket, so a second run is a 409 ticket_busy" 409 ".error == \"ticket_busy\" and .run_id == \"$RUN_ID\""
req GET "/webhook/run-sync?id=$RUN_ID"
check "the ticket is failed and in sync while the run waits" 200 '.tracker.status == "failed" and .tracker.expected == "failed" and .in_sync == true'
act approve_mr
check "a gate action on a failed run is a 409 invalid_state naming FAILED" 409 '.error == "invalid_state" and .state == "FAILED"'
req POST /webhook/dev/failures '{"clear":true}'
act restart
check "restart is accepted and the run is running again" 202 '.state == "RUNNING"'
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
check "the restart runs Open MR again as a second row, and plan and implement do not run again" 200 '.state == "AWAITING_MR_REVIEW" and .error == null and ([.steps[] | select(.step == "open_mr") | .iteration] == [1, 2]) and ([.steps[] | select(.step == "open_mr")][1].status == "done") and ([.steps[] | select(.step == "plan")] | length) == 1 and ([.steps[] | select(.step == "implement")] | length) == 1 and (.mr.id | length) > 0'
act restart
check "restart outside FAILED is a 409 invalid_state naming the state" 409 '.error == "invalid_state" and .state == "AWAITING_MR_REVIEW"'
req GET "/webhook/run-sync?id=$RUN_ID"
check "after the restart the ticket is in-review with the one open pull request, in sync" 200 '.in_sync == true and .tracker.status == "in-review" and .mr.state == "open" and .mr.in_sync == true'
act approve_mr
wait_run "$RUN_ID" '.state == "COMPLETED"' || true
check "and the restarted run completes with its result" 200 '.state == "COMPLETED" and (.result.mr_url | length) > 0 and .result.comment_id != null'

echo "a run that investigates first"
req POST /webhook/runs "{\"ticket_id\":\"$TICKET_ID\",\"budget_preset\":\"200k\",\"pipeline\":\"investigate-first\"}"
check "a run on the investigate-first pipeline is accepted" 202 '.run_id | startswith("run-2-")'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_INVESTIGATION_APPROVAL"' || true
check "the run stops at the investigation gate, before any plan, with a reference to the stored findings" 200 '.state == "AWAITING_INVESTIGATION_APPROVAL" and .gate.kind == "investigation" and .gate.artifact.name == "investigation.md" and .gate.artifact.version == 1 and .gate.reworks_left == 3 and ([.steps[].step] == ["fetch_ticket", "investigate", "approve_investigation"]) and .pipeline.id == "investigate-first"'
req GET "/webhook/run-artifact?id=$RUN_ID&name=investigation.md"
check "the findings are readable through the n8n route, as a session artifact written by the investigate step" 200 '.writer == "session" and .step == "investigate" and (.content | startswith("---")) and (.content | contains("## Findings"))'
act approve_plan
check "a plan action at the investigation gate is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_INVESTIGATION_APPROVAL"'
act request_changes '{"feedback":"Check the retry path too.","size":"large"}'
wait_run "$RUN_ID" '.state == "AWAITING_INVESTIGATION_APPROVAL" and .gate.artifact.version == 2' || true
check "feedback reruns the investigation as a new version with one rework used" 200 '.gate.artifact.version == 2 and .gate.reworks_left == 2 and ([.steps[] | select(.step == "investigate")] | length) == 2'
req GET "/webhook/run-artifact?id=$RUN_ID&name=feedback.json"
check "the feedback and size are stored by the engine for the rerun" 200 '.writer == "engine" and (.content | fromjson | .gate == "investigation" and .text == "Check the retry path too." and .size == "large")'
act approve_investigation
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "approving the findings continues to the plan gate" 200 '.state == "AWAITING_PLAN_APPROVAL" and .gate.kind == "plan"'
act cancel
wait_run "$RUN_ID" '.state == "CANCELLED"' || true

# One shaping session on a spec template, from Start to the implement step, checked for what only that template writes.
# The fake shaper writes the two canned decisions in both templates, so the counts are the same and the spec differs.
shaped_run() { # TEMPLATE SPEC_SECTION
  local template="$1" section="$2" start_body
  echo "a run that shapes first, on the $template spec template"
  start_body="$(jq -nc --arg t "$ticket_id" --arg tpl "$template" '{ticket_id: $t, budget_preset: "200k", pipeline: "shaped", spec_template: $tpl}')"
  # The cancelled run above releases its ticket a moment after it reads CANCELLED.
  for _ in $(seq 1 30); do
    req POST /webhook/runs "$start_body"
    [ "$(jq -r '.error // empty' <<<"$BODY")" != "ticket_busy" ] && break
    sleep 1
  done
  check "a run on the shaped pipeline with the $template template is accepted" 202 '.run_id | startswith("run-2-")'
  RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
  wait_run "$RUN_ID" '.state == "AWAITING_DECISIONS"' || true
  # A stack with SFCT_DRAWIO_EXPORT set adds the figure pair to the artifacts, and CI runs without it: figures are not what this check owns.
  check "the run keeps the $template template and stops at the decisions gate with the open decisions and stored artifacts" 200 ".state == \"AWAITING_DECISIONS\" and .pipeline.spec_template == \"$template\" and .gate.kind == \"decisions\" and .gate.round == 1 and .gate.rounds_left == 3 and (.gate.open | length) > 0 and ([.gate.artifacts[].name | select(startswith(\"figure-\") | not)] | sort) == ([\"decisions.json\", \"spec.md\", \"visual-sign.html\", \"spec.json\"] | sort)"
  OPEN_IDS="$(jq -c '[.gate.open[] | {decision_id: ., option_id: "a"}]' <<<"$BODY")"
  req GET "/webhook/run-artifact?id=$RUN_ID&name=spec.json"
  check "the first spec names the $template template and the engine's cut asked both decisions" 200 '.writer == "engine" and (.content | fromjson | .template == "'"$template"'" and ([.decisions[] | select(.tier == "ask")] | length) == 2)'
  act approve_spec
  check "an approve_spec action at the decisions gate is a 409 invalid_state" 409 '.error == "invalid_state" and .state == "AWAITING_DECISIONS"'
  act answer_decisions '{"answers":[{"decision_id":"nope","option_id":"a"}]}'
  check "an answer to a decision that is not open is refused" 400 '.error == "invalid_payload"'
  act answer_decisions "{\"answers\":$OPEN_IDS}"
  wait_run "$RUN_ID" '.state == "AWAITING_SPEC_APPROVAL"' || true
  check "answering every open decision moves the run to the spec gate, with no problems and no overlap" 200 '.state == "AWAITING_SPEC_APPROVAL" and .gate.kind == "spec" and .gate.open == [] and .gate.revisions_left == 3 and .gate.problems == [] and .gate.warnings == [] and .gate.overlaps == []'
  req GET "/webhook/run-artifact?id=$RUN_ID&name=answers.json"
  check "the answers are stored by the engine" 200 '.writer == "engine" and (.content | fromjson | .round == 1)'
  req GET "/webhook/run-artifact?id=$RUN_ID&name=spec.md"
  check "the spec is a session artifact written by the shape step, with the $template sections" 200 '.writer == "session" and .step == "shape" and (.content | startswith("---")) and (.content | contains("'"$section"'"))'
  act approve_spec
  wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW"' || true
  check "approving the spec makes it the plan: the run goes on to implement with no plan step" 200 '.state == "AWAITING_MR_REVIEW" and ([.steps[].step] | index("plan")) == null and ([.steps[].step] | index("implement")) != null'
  act cancel
  wait_run "$RUN_ID" '.state == "CANCELLED"' || true
  # The workflow stores the run record after it reads CANCELLED.
  for _ in $(seq 1 20); do
    req GET "/webhook/run-artifact?id=$RUN_ID&name=run.json"
    [ "$STATUS" = 200 ] && break
    sleep 1
  done
  check "the run record keeps the decision counts of the $template session: both asked, none left to the agent" 200 '(.content | fromjson | .decision_counts == {"asked": 2, "agent": 0, "fact": 0, "reopened": 0})'
}
ticket_id="$TICKET_ID"
shaped_run decision-cards "## Spec"
shaped_run superpowers "## Approaches considered"

echo "a run that fails"
req POST /webhook/runs '{"ticket_id":"99999","budget_preset":"100k"}'
BAD_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
echo "  (an unknown ticket fails fast; this takes a few seconds)"
for _ in $(seq 1 30); do
  req GET "/webhook/run?id=$BAD_ID"
  [ "$(jq -r '.state // empty' <<<"$BODY")" = "FAILED" ] && break
  sleep 1
done
check "an unknown ticket ends FAILED with a readable error" 200 '.state == "FAILED" and .error.step == "fetch_ticket" and (.error.message | length) > 0'
RUN_ID="$BAD_ID"
act restart
wait_run "$RUN_ID" '.state == "FAILED" and ([.steps[] | select(.step == "fetch_ticket")] | length) == 2' || true
check "a restart with the cause still there runs the failed step again and fails again, with the error shown" 200 '.state == "FAILED" and ([.steps[] | select(.step == "fetch_ticket") | .iteration] == [1, 2]) and .error.step == "fetch_ticket"'
act cancel
check "a failed run can be cancelled" 202 '.state == "CANCELLED"'
wait_run "$RUN_ID" '.state == "CANCELLED"' || true
act restart
check "a cancelled run cannot be restarted" 409 '.error == "invalid_state" and .state == "CANCELLED"'

echo
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
