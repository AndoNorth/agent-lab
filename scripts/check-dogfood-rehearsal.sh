#!/usr/bin/env bash
# check-dogfood-rehearsal.sh
#
# The checks of a dogfood pass that need no GitHub, for a run on the mock profile (scripts/live-pass.sh --dogfood --rehearse):
# the run on the agent-lab target reaches its plan gate, is approved, reaches its merge request gate with files changed, and the
# merge request's title follows this repo's title rule (python/title_check.py) and its body closes the issue. It stops there:
# scripts/check-token-leak.sh --run ID --finish approves the merge request, as in a live pass.
# Usage: ./scripts/check-dogfood-rehearsal.sh --run ID
# Environment: SFCT_N8N_URL, SFCT_HARNESS_WAIT_S (default 600), and N8N_API_KEY as every script in this folder.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/lib/n8n.sh"
n8n_load_config
[ "${1:-}" = --run ] && [ -n "${2:-}" ] || { sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2; }
RUN="$2"
FAILS=0
check() { if [ "$2" = true ]; then echo "  PASS  $1"; else echo "  FAIL  $1${3:+ ($3)}"; FAILS=$((FAILS + 1)); fi; }
j() { curl -s -m 30 "$@"; }
view() { j "$SFCT_N8N_URL/webhook/run?id=$RUN"; }
wait_state() { # SECONDS STATE: waits for STATE, stopping early at a terminal one
  local deadline=$((SECONDS + $1)) state=""
  while [ "$SECONDS" -lt "$deadline" ]; do
    state="$(view | jq -r '.state // empty')"
    case "$state" in "$2" | FAILED | CANCELLED | COMPLETED) echo "$state"; return ;; esac
    sleep 3
  done
  echo "${state:-timeout}"
}

echo "rehearsal check of run $RUN"
[ "$(j "$SFCT_N8N_URL/webhook/profile" | jq -r .profile)" = mock ] || { echo "not on the mock profile, stopping" >&2; exit 2; }
state="$(wait_state 300 AWAITING_PLAN_APPROVAL)"
v="$(view)"
check "the run reaches its plan gate with a plan" "$(jq -r '.state == "AWAITING_PLAN_APPROVAL" and (.gate.plan_md | length) > 40' <<<"$v")" "state $state"
j -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "$(jq -nc --arg id "$RUN" '{run_id: $id, action: "approve_plan", payload: {}}')" >/dev/null
state="$(wait_state "${SFCT_HARNESS_WAIT_S:-600}" AWAITING_MR_REVIEW)"
v="$(view)"
check "the run reaches its merge request gate" "$([ "$state" = AWAITING_MR_REVIEW ] && echo true || echo false)" "$(jq -c '.error' <<<"$v")"
check "the merge request has files changed" "$(jq -r '(.gate.files_changed | length) > 0' <<<"$v")"
# The local code host keeps one JSON record per merge request, which the run's branch names.
mr="$(docker exec "ticket-agent${SFCT_STACK_SUFFIX:-}-local-backend-1" sh -c 'cat /local-git/mrs/*.json' | jq -s --arg b "agent/1-${RUN: -8}" '[.[] | select(.branch == $b)][0] // {}')"
title="$(jq -r '.title // empty' <<<"$mr")"
echo "  merge request title: $title"
check "the merge request is open" "$(jq -r '.state == "open"' <<<"$mr")" "$(jq -c '{state, branch}' <<<"$mr")"
check "its body closes the issue" "$(jq -r '(.body // "") | startswith("Closes #1.")' <<<"$mr")"
python3 "$ROOT/python/title_check.py" title "$title" >/dev/null 2>&1 && ok=true || ok=false
check "the title passes python/title_check.py" "$ok" "$title"
check "the title names the issue" "$([[ "$title" == *"[#1]"* ]] && echo true || echo false)" "$title"
echo "  spent: $(jq -c '.budget | {total: .spent_tokens, plan: .phases.plan.spent, implement: .phases.implement.spent}' <<<"$v")"
[ "$FAILS" = 0 ] && echo "All checks passed." || { echo "$FAILS check(s) failed."; exit 1; }
