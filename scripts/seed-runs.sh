#!/usr/bin/env bash
# seed-runs.sh
#
# Starts a fixed set of runs on the mock stack and drives each one to its end through n8n, so the run list, the run page
# and the metrics routes have data. Twelve runs on twelve seeded tickets: clean completions, a plan sent back, a merge
# request sent back, both, a round of answered questions, a cancel at each gate, and one whose implement job meets a
# refusal from the workspace guard and one from the session's allow list (label sim:refusal). Three run on the fake
# harness's fixture build `next` (label sim:build-next) and nine on its default build, so the metrics have one build
# with 8 or more ended runs and one with fewer.
#
# It needs the mock profile on the fake harness, and a run-start cap with room for twelve runs in the hour:
#   SFCT_RATE_CAP_PER_HOUR=50 ./scripts/stack.sh mock up
# The mock tracker is reset to its seeds first, and the labels are added to the mock GitHub issues, so
# seeds/tickets.json stays as it is. Open runs are cancelled first, since one would hold its ticket. The mock LLM is
# switched to its fixed-reply mode and put back when the script ends. Each run adds to the list: a second seed adds
# twelve more.
#
# Usage:
#   ./scripts/seed-runs.sh
#   SFCT_N8N_URL=http://localhost:15678 SFCT_MOCK_ADMIN_DIRECT_URL=http://localhost:18000/_admin ./scripts/seed-runs.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
MOCK="${SFCT_MOCK_ADMIN_DIRECT_URL%/_admin}"
# The mock GitHub accepts any bearer token, and asks for the API version header as GitHub does.
GITHUB=(-H "Authorization: Bearer mock-token-not-a-secret" -H "X-GitHub-Api-Version: 2022-11-28" -H "Content-Type: application/json")

# issue | labels to add | the end it must reach | the person's actions, in order
SEEDS=(
  "2||COMPLETED|plan:approve mr:approve"
  "13||COMPLETED|plan:approve mr:approve"
  "4||COMPLETED|plan:approve mr:approve"
  "7||COMPLETED|plan:reject plan:approve mr:approve"
  "11||COMPLETED|plan:approve mr:changes mr:approve"
  "1||COMPLETED|plan:reject plan:approve mr:changes mr:approve"
  "16||COMPLETED|answer plan:approve mr:approve"
  "6|sim:refusal|COMPLETED|plan:approve mr:approve"
  "15||CANCELLED|plan:cancel"
  "10|sim:build-next|COMPLETED|plan:approve mr:approve"
  "12|sim:build-next|COMPLETED|plan:reject plan:approve mr:approve"
  "14|sim:build-next|CANCELLED|plan:approve mr:cancel"
)

STATUS=""
BODY=""
# req METHOD PATH [JSON]  ->  sets STATUS and BODY
req() {
  local method="$1" path="$2" data="${3:-}" out
  local args=(-s -m 30 -w $'\n%{http_code}' -X "$method" "$SFCT_N8N_URL$path" -H 'Content-Type: application/json')
  [ -n "$data" ] && args+=(-d "$data")
  out="$(curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

# wait_run RUN_ID JQ_FILTER [SECONDS]  ->  polls the run until the filter is true on its view
wait_run() {
  local id="$1" filter="$2" tries="${3:-120}"
  for _ in $(seq 1 "$tries"); do
    req GET "/webhook/run?id=$id"
    [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ] && return 0
    sleep 1
  done
  return 1
}

# wait_gate RUN_ID STATE STEP N  ->  until the run is in STATE with its Nth STEP row waiting. Counting the rows keeps a
# second visit to a gate apart from the first, which the view can still show just after an action.
wait_gate() {
  wait_run "$1" ".state == \"$2\" and ([.steps[] | select(.step == \"$3\")] | length) == $4 and .steps[-1].status == \"waiting\""
}

act() { req POST /webhook/run-action "$(jq -nc --arg id "$1" --arg a "$2" --argjson p "${3:-null}" '{run_id: $id, action: $a, payload: $p}')"; }

# drive RUN_ID ACTION...  ->  takes each action at its gate, failing on the first gate not reached or action refused
drive() {
  local run="$1" step plan=1 review=1 asked=1
  shift
  for step in "$@"; do
    case "$step" in
      answer)
        wait_gate "$run" AWAITING_ANSWER answer "$asked" || { echo "    no question round $asked" >&2; return 1; }
        act "$run" answer "$(jq -c '{answers: [.gate.questions[] | {id, text: "The payment step, on every retry."}]}' <<<"$BODY")"
        asked=$((asked + 1)) ;;
      plan:*)
        wait_gate "$run" AWAITING_PLAN_APPROVAL approve_plan "$plan" || { echo "    no plan gate $plan" >&2; return 1; }
        case "${step#plan:}" in
          approve) act "$run" approve_plan ;;
          reject) act "$run" reject_plan '{"feedback":"Name the files the change touches."}'; plan=$((plan + 1)) ;;
          cancel) act "$run" cancel ;;
        esac ;;
      mr:*)
        wait_gate "$run" AWAITING_MR_REVIEW review_mr "$review" || { echo "    no merge request gate $review" >&2; return 1; }
        case "${step#mr:}" in
          approve) act "$run" approve_mr ;;
          changes) act "$run" request_changes '{"feedback":"Add a test for the failure path."}'; review=$((review + 1)) ;;
          cancel) act "$run" cancel ;;
        esac ;;
    esac
    [ "$STATUS" = 202 ] || { echo "    $step answered $STATUS: ${BODY:0:200}" >&2; return 1; }
  done
}

echo "seeding runs through $SFCT_N8N_URL"
req GET /webhook/profile
jq -e '.profile == "mock" and .harness == "fake"' <<<"$BODY" >/dev/null \
  || { echo "seed-runs needs the mock profile on the fake harness, and $SFCT_N8N_URL answered: ${BODY:0:200}" >&2; exit 2; }
req GET /webhook/rate
ROOM="$(jq -r '(.cap // 0) - (.used // 0)' <<<"$BODY" 2>/dev/null || echo 0)"
[ "$ROOM" -ge "${#SEEDS[@]}" ] 2>/dev/null \
  || { echo "the run-start cap has room for ${ROOM:-0} runs and the seed starts ${#SEEDS[@]}: bring the stack up with SFCT_RATE_CAP_PER_HOUR=50" >&2; exit 2; }

llm_mode_fixed
trap restore_llm_mode EXIT
cancel_open_runs
curl -fs -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null || { echo "could not reset the mock service at $SFCT_MOCK_ADMIN_DIRECT_URL" >&2; exit 2; }

FAILS=0
SEEDED=()
for seed in "${SEEDS[@]}"; do
  IFS='|' read -r issue labels want actions <<<"$seed"
  if [ -n "$labels" ]; then
    curl -fs -X POST "$MOCK/github/repos/mock/sandbox/issues/$issue/labels" "${GITHUB[@]}" \
      -d "$(jq -nc --arg l "$labels" '{labels: ($l | split(","))}')" >/dev/null \
      || { echo "could not label mock issue $issue" >&2; exit 2; }
  fi
  req POST /webhook/runs "{\"ticket_id\":\"$issue\",\"budget_preset\":\"200k\"}"
  run="$(jq -r '.run_id // empty' <<<"$BODY")"
  if [ "$STATUS" != 202 ] || [ -z "$run" ]; then
    echo "  FAIL  issue $issue did not start ($STATUS: ${BODY:0:200})"
    FAILS=$((FAILS + 1))
    continue
  fi
  SEEDED+=("$run")
  # shellcheck disable=SC2086  # the actions are one word each
  if drive "$run" $actions && wait_run "$run" ".state == \"$want\""; then
    echo "  ok    $run ${labels:-default build}: $want after $actions"
  else
    state="$(jq -r '.state // "unreadable"' <<<"$BODY" 2>/dev/null || echo unreadable)"
    echo "  FAIL  $run ended $state, not $want"
    FAILS=$((FAILS + 1))
    cancel_run "$run" || true
  fi
done

req GET /webhook/runs
for run in "${SEEDED[@]}"; do
  jq -e --arg id "$run" 'any(.[]; .run_id == $id)' <<<"$BODY" >/dev/null \
    || { echo "  FAIL  the run list does not show $run"; FAILS=$((FAILS + 1)); }
done
echo "seeded ${#SEEDED[@]} runs, $FAILS failed"
[ "$FAILS" -eq 0 ]
