#!/usr/bin/env bash
# One run through hc_dispatch against the stand-in dispatch host, then the token leak check on a second one:
#   - the run is started with a dummy Claude token through the secret handle path, passes Preflight, stops at the plan
#     gate with the fake claude's plan, and after approval stops at the MR gate with the fake claude's edit on the branch
#   - hc on the runner is paired with the stand-in, and after the run the host holds no sandbox, branch, session or staged file
#   - the repo's workspace-template/ is byte for byte what git holds, because the host works on its own copy
#   - scripts/check-token-leak.sh passes with the hc harness
# Usage: verify.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts/env.sh"

fails=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
check() { # <description> <observed> <expected>
	if [ "$2" = "$3" ]; then pass "$1"; else fail "$1: expected '$3', observed '$2'"; fi
}

[ "$(verify_stack_dispatch)" = 1 ] || { echo "verify: the stack was not started with --dispatch, run launch.sh --dispatch (run.sh dispatch does)" >&2; exit 1; }
runner="$(verify_runner_container)"
host="$(verify_dispatch_container)"
[ -n "$runner" ] && [ -n "$host" ] || { echo "verify: no agent-runner or dispatch-host container for $SFCT_STACK_SUFFIX" >&2; exit 1; }
# The host's own commands run as its lab user, the one hc dispatches as.
on_host() { docker exec -u lab "$host" "$@"; }
WORKSPACE=/home/lab/workspace
view() { curl -fsS -m 30 "$SFCT_N8N_URL/webhook/run?id=$RUN_ID"; }
wait_state() { # <state> [tries]
	local i state
	for i in $(seq 1 "${2:-120}"); do
		state="$(view | jq -r '.state // empty')"
		[ "$state" = "$1" ] && return 0
		case "$state" in FAILED | CANCELLED | BUDGET_EXCEEDED | COMPLETED) echo "run $RUN_ID ended in $state while waiting for $1: $(view | jq -c '.error')" >&2; return 1 ;; esac
		sleep 1
	done
	echo "run $RUN_ID did not reach $1 in time, it is in $(view | jq -r .state)" >&2
	return 1
}
act() { curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "$(jq -nc --arg id "$RUN_ID" --arg a "$1" '{run_id: $id, action: $a, payload: null}')" >/dev/null; }

curl -fsS -m 30 -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null
for id in $(curl -fsS "$SFCT_N8N_URL/webhook/runs" | jq -r '.[]? | select(.state | IN("COMPLETED","CANCELLED") | not) | .run_id'); do
	curl -fsS -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null
done
before="$(git -C "$SFCT_VERIFY_REPO_ROOT" status --porcelain -- workspace-template)"

echo "== the stand-in host before the run"
check "the stand-in's workspace is a git copy with its own commit" "$(on_host git -C "$WORKSPACE" log --format=%s -1)" "workspace template copy"
check "the stand-in holds no sandbox yet" "$(on_host sh -c "ls ~/.lab/worktrees 2>/dev/null | wc -l")" "0"

echo "== a run through hc_dispatch with a dummy token"
TICKET_ID="$(curl -fsS "$SFCT_N8N_URL/webhook/tickets" | jq -r '.[] | select(.title | startswith("HOOK-102")) | .id')"
DUMMY="sk-ant-oat01-DUMMY$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24 || true)"
HANDLE="$(jq -n --arg v "$DUMMY" '{value: $v, uses: 20, ttl_s: 3600}' | curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/secrets" -H 'Content-Type: application/json' --data-binary @- | jq -r '.handle // empty')"
[ -n "$HANDLE" ] || { echo "verify: POST /webhook/secrets returned no handle" >&2; exit 1; }
RUN_ID="$(jq -n --arg t "$TICKET_ID" --arg h "$HANDLE" '{ticket_id: $t, budget_preset: "100k", secret_handle: $h, claude_model: "claude-haiku-5-5", claude_effort: "low"}' \
	| curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' --data-binary @- | jq -r '.run_id // empty')"
[ -n "$RUN_ID" ] || { echo "verify: POST /webhook/runs returned no run id" >&2; exit 1; }
echo "run $RUN_ID on ticket $TICKET_ID"
trap 'act cancel 2>/dev/null || true' EXIT

wait_state AWAITING_PLAN_APPROVAL || { fail "the run reaches the plan gate"; echo "verify: $fails check(s) failed"; exit 1; }
pass "the run reaches the plan gate"
check "Preflight ran and passed on the stand-in" "$(view | jq -r '[.steps[] | select(.step == "preflight")] | .[0].status')" "done"
check "the plan on the gate is the fake claude's" "$(view | jq -r '.gate.plan_md | contains("Add a line saying the change was made")')" "true"
check "the plan step names the model the run asked for" "$(view | jq -r '[.steps[] | select(.step == "plan")] | .[0].detail.model')" "claude-haiku-5-5"
act approve_plan
wait_state AWAITING_MR_REVIEW || { fail "the run reaches the MR gate"; echo "verify: $fails check(s) failed"; exit 1; }
pass "the run reaches the MR gate"
check "the implement step is done" "$(view | jq -r '[.steps[] | select(.step == "implement")] | .[0].status')" "done"
trace="$(curl -fsS "$SFCT_N8N_URL/webhook/run-trace?id=$RUN_ID&step=implement&iteration=1" || true)"
check "the trace holds the fake claude's Edit call" "$(jq -r '[.entries[]? | select(.tool == "Edit")] | length > 0' <<<"$trace" 2>/dev/null)" "true"
branch="$(view | jq -r '.mr.branch // empty')"
check "the merge request is open on the mock code host, from the agent's branch" "$(curl -fsS -m 30 -H 'Authorization: Bearer mock-token-not-a-secret' -H 'X-GitHub-Api-Version: 2022-11-28' "${SFCT_MOCK_ADMIN_DIRECT_URL%/_admin}/github/repos/mock/sandbox/pulls?state=open&per_page=100" | jq -r --arg b "$branch" '[.[] | select(.head.ref == $b)] | length')" "1"
check "the branch holds the fake claude's edit" "$(docker exec -e GIT_CONFIG_GLOBAL=/etc/runner-gitconfig "$runner" git -C /git/repo.git show "$branch:README.md" 2>/dev/null | grep -c 'Changed by the stand-in claude')" "1"
check "hc on the runner is paired with the stand-in" "$(docker exec "$runner" hc machine ls | jq -r '[.machines[].name] | index("dispatch-stand-in") != null')" "true"

act approve_mr
wait_state COMPLETED 60 || fail "the run completes after the MR is approved"
check "the run completed" "$(view | jq -r .state)" "COMPLETED"
trap - EXIT

echo "== the stand-in host after the run"
check "no sandbox directory is left" "$(on_host sh -c "ls ~/.lab/worktrees 2>/dev/null | wc -l")" "0"
check "no worktree is left on the host's repo" "$(on_host git -C "$WORKSPACE" worktree list | wc -l)" "1"
check "no run branch is left on the host's repo" "$(on_host git -C "$WORKSPACE" branch --list 'run/*' | wc -l)" "0"
check "no staged token or prompt file is left" "$(on_host sh -c 'ls "$XDG_RUNTIME_DIR" | grep -c -E "\.(tok|prompt)$" || true')" "0"
check "no hc session is left" "$(on_host hc ls --all | jq -r '.terminals // . | length')" "0"
check "the host's copy is still at the commit it started from, and clean" "$(on_host git -C "$WORKSPACE" status --porcelain | wc -l) $(on_host git -C "$WORKSPACE" rev-parse --short HEAD)" "0 $(docker exec "$host" cat /run/dispatch/ready)"
check "the DUMMY token was never written anywhere on the host" "$(docker exec "$host" sh -c 'grep -rIl -F -- "$1" /home /run /tmp /var 2>/dev/null | wc -l' _ "$DUMMY")" "0"
check "workspace-template/ in this checkout is unchanged" "$(git -C "$SFCT_VERIFY_REPO_ROOT" status --porcelain -- workspace-template)" "$before"

echo "== check-token-leak.sh with the hc harness"
if SFCT_CODEHOST_BACKEND=github "$SFCT_VERIFY_REPO_ROOT/scripts/check-token-leak.sh"; then pass "check-token-leak.sh passes"; else fail "check-token-leak.sh failed (exit $?)"; fi

if [ "$fails" = 0 ]; then echo "verify: the dispatch checks passed"; else echo "verify: $fails check(s) failed" >&2; exit 1; fi
