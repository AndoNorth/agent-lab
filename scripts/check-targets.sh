#!/usr/bin/env bash
# check-targets.sh
#
# Checks run targets (docs/system-design/targets.md) through n8n on the mock profile: the targets route, what a run start
# refuses, and a targeted run through the plan gate to the MR gate, with the scope a working directory gives it.
# The `fake` harness applies canned patches, so no Claude session is started and no token is needed.
#
# Needs the mock stack with the mock targets (seeds/targets-mock.yaml): ./scripts/verify-stack.sh up
# Usage:
#   eval "$(./scripts/verify-stack.sh env)"; ./scripts/check-targets.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${SFCT_INTEGRATION_KEY:?SFCT_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"
cleanup() { cancel_open_runs || true; }
trap cleanup EXIT
cancel_open_runs

# The tracker decides the ticket id: the file tracker keys tickets by their key, the GitHub mock by issue number.
# HOOK-102 is the seeded ticket with a canned patch on both.
case "${SFCT_TRACKER_BACKEND:-github}" in file) TICKET=HOOK-102 ;; *) TICKET=2 ;; esac
FAILS=0
STATUS=""
BODY=""
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }

req() {
  local method="$1" path="$2" data="${3:-}" out
  local args=(-s -w $'\n%{http_code}' -X "$method" "$SFCT_N8N_URL$path" -H 'Content-Type: application/json')
  [ -n "$data" ] && args+=(-d "$data")
  out="$(curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}
check() {
  local desc="$1" expected="$2" filter="${3:-true}"
  if [ "$STATUS" = "$expected" ] && [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ]; then
    pass "$desc"
  else
    fail "$desc (status $STATUS, body: ${BODY:0:240})"
  fi
}
wait_run() {
  local id="$1" filter="$2" tries="${3:-60}"
  for _ in $(seq 1 "$tries"); do
    req GET "/webhook/run?id=$id"
    [ "$(jq -r "$filter" <<<"$BODY" 2>/dev/null)" = "true" ] && return 0
    sleep 1
  done
  return 1
}
start() { req POST /webhook/runs "$(jq -nc --arg t "$TICKET" --argjson extra "$1" '{ticket_id: $t, budget_preset: "200k"} + $extra')"; }
# begin BODY  ->  starts a run (waiting out a cancelled one that still holds the ticket) and sets RUN_ID, or fails
begin() {
  RUN_ID=""
  for _ in $(seq 1 20); do
    start "$1"
    [ "$STATUS" = 202 ] && { RUN_ID="$(jq -r '.run_id' <<<"$BODY")"; return 0; }
    sleep 1
  done
  fail "could not start a run for $1 (status $STATUS, body: ${BODY:0:200})"
  return 1
}
act() { req POST /webhook/run-action "$(jq -nc --arg id "$1" --arg a "$2" '{run_id: $id, action: $a}')"; }

echo "run targets check against $SFCT_N8N_URL"

echo "the targets route"
req GET /webhook/targets
check "lists the mock targets with sandbox as the default" 200 '.default == "sandbox" and ([.targets[].id] == ["sandbox","mock-service","mock-deploy","mock-shaped"])'
check "gives the Start page ids, names, working directories and write flags, and a pipeline only where one is named" 200 'all(.targets[]; ((keys - ["pipeline"]) | sort) == ["id","kind","name","workdirs","write"]) and ([.targets[] | select(has("pipeline")) | .id] == ["mock-shaped"]) and ((.targets[] | select(.id == "mock-shaped") | .pipeline) == "shaped")'
check "a read only target says so" 200 '(.targets[] | select(.id == "mock-deploy") | .write) == false'

echo "what a run start refuses"
start '{"target":"nope"}'
check "an unknown target is a 400" 400 '.error | contains("unknown target")'
start '{"target":"mock-service","workdir":"../x"}'
check "a working directory with .. is a 400" 400 '.error == "invalid workdir"'
start '{"target":"mock-service","workdir":"/etc"}'
check "an absolute working directory is a 400" 400 '.error == "invalid workdir"'
start '{"target":"mock-deploy","workdir":"."}'
check "a read only target is a 400" 400 '.error | contains("read only")'

echo "a targeted run"
start '{"target":"mock-service","workdir":"."}'
check "a run on mock-service with the whole repo starts" 202 '.run_id | startswith("run-'"$TICKET"'-")'
RUN_ID="$(jq -r '.run_id // empty' <<<"$BODY")"
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
check "it reaches the plan gate" 200 '.state == "AWAITING_PLAN_APPROVAL" and .gate.kind == "plan"'
act "$RUN_ID" approve_plan
wait_run "$RUN_ID" '.state == "AWAITING_MR_REVIEW" or .state == "FAILED"' 90 || true
check "after approval it reaches the MR gate with the branch pushed and the three files of the canned patch" 200 '.state == "AWAITING_MR_REVIEW" and .gate.kind == "mr" and (.mr.branch | startswith("agent/")) and (.gate.files_changed | length) == 3'
req GET "/webhook/run-sync?id=$RUN_ID"
check "the tracker and the merge request agree" 200 '.in_sync == true'
act "$RUN_ID" cancel
wait_run "$RUN_ID" '.state == "CANCELLED"' || true

echo "the scope a working directory gives"
begin '{"target":"mock-service","workdir":"src"}'
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL"' || true
act "$RUN_ID" approve_plan
wait_run "$RUN_ID" '.state == "FAILED" or .state == "AWAITING_MR_REVIEW"' 90 || true
check "a change outside the working directory cannot be applied, so the run fails at implement" 200 '.state == "FAILED" and .error.step == "implement"'
# A failed run waits for a restart or a cancel and keeps its ticket until then.
act "$RUN_ID" cancel
wait_run "$RUN_ID" '.state == "CANCELLED"' || true
begin '{"target":"mock-service","workdir":"nodir"}'
wait_run "$RUN_ID" '.state == "AWAITING_PLAN_APPROVAL" or .state == "FAILED"' || true
act "$RUN_ID" approve_plan
wait_run "$RUN_ID" '.state == "FAILED"' 90 || true
check "a working directory that does not exist fails the run before any edit" 200 '.state == "FAILED" and (.error.message | test("does not exist|workdir"; "i"))'

echo
if [ "$FAILS" -eq 0 ]; then echo "all checks passed"; else echo "$FAILS check(s) failed"; exit 1; fi
