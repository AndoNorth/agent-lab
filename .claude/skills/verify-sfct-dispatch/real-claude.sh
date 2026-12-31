#!/usr/bin/env bash
# One real Claude Code session through hc_dispatch, on a stand-in that runs the runner image's own claude
# (launch.sh --dispatch --real-claude), with a person's own Claude token:
#   - the token is pasted at a hidden prompt on the terminal and stored behind a secret handle, as the Start page stores it,
#     and a run starts on HOOK-102 with Haiku 5.5 at low effort on the 200k preset. With --run ID it picks up a run a person
#     started on the Start page with their token instead, as long as that run has not passed its MR gate
#   - Preflight passes on the stand-in, the plan on the gate is the model's, and the plan is approved
#   - the implement session edits the repo through its own tool calls and runs its tests, and the merge request opens with
#     that change
#   - scripts/check-token-leak.sh --run ID --finish finds the token nowhere at the MR gate, approves the merge request, checks
#     the handle is revoked and finds the token nowhere after the run completes
#   - the stand-in holds no sandbox, worktree, run branch, staged file or session afterwards, and no state of Claude Code's in
#     the lab user's home or /tmp
# The run spends the token's own account, at most the 200k preset's 200,000 tokens. A size S ticket on Haiku has taken about 50,000.
# Usage: real-claude.sh [--run ID], or through verify.sh --real-claude (run.sh dispatch script -- --real-claude)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts/env.sh"

RUN_ARG=""
while [ $# -gt 0 ]; do
	case "$1" in
		--real-claude) ;;
		--run) [ -n "${2:-}" ] || { echo "verify: --run needs a run id" >&2; exit 2; }; RUN_ARG="$2"; shift ;;
		*) echo "verify: unknown argument $1 (--real-claude [--run ID])" >&2; exit 2 ;;
	esac
	shift
done

[ "$(verify_stack_dispatch)" = 1 ] && [ "$(verify_stack_claude)" = real ] \
	|| { echo "verify: the stand-in does not run the real claude: run launch.sh --dispatch --real-claude (run.sh dispatch script -- --real-claude does)" >&2; exit 1; }
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
[ -n "$runner" ] && [ -n "$host" ] || { echo "verify: no agent-runner or dispatch-host container for $SFCT_STACK_SUFFIX" >&2; exit 1; }

TICKET=HOOK-102
MODEL=claude-haiku-5-5
# The fake claude's plan, which a real session never writes.
FAKE_PLAN="Add a line saying the change was made"
RUN_ID=""

# The token is read from the terminal, never from stdin: run.sh hands its stdin to prepare.sh and every program it starts,
# and a token piped there could be read by one of them first. It goes from the prompt into the request body through pipes
# and shell variables only, never into a program's arguments.
store_token() {
	local token="" handle
	if ! { exec 3<>/dev/tty; } 2>/dev/null; then
		echo "verify: no terminal to paste a token into. Start the run on the Start page ($SFCT_VERIFY_WEB_URL) with your token, then pass --run <run id>" >&2
		exit 1
	fi
	printf 'Paste the Claude token this run may spend (it is not shown), then press Enter: ' >&3
	IFS= read -r -s token <&3 || true
	printf '\n' >&3
	exec 3>&-
	case "$token" in sk-ant-?*) ;; *) echo "verify: that is not a Claude token, which starts sk-ant-" >&2; exit 1 ;; esac
	# The Start page's own values (web/src/lib/api.ts): plan and implement redeem one use each, and the leak check one more.
	handle="$(printf '%s' "$token" | jq -Rs '{value: ., uses: 8, ttl_s: 3600}' \
		| curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/secrets" -H 'Content-Type: application/json' --data-binary @- | jq -r '.handle // empty')"
	[ -n "$handle" ] || { echo "verify: POST /webhook/secrets returned no handle" >&2; exit 1; }
	HANDLE="$handle"
}

# Waits until the run is in one of the states (a |-separated list) and prints the state. A run that ends first fails.
wait_for() { # <states> [tries]
	local i state
	for i in $(seq 1 "${2:-900}"); do
		state="$(view | jq -r '.state // empty')"
		case "|$1|" in *"|$state|"*) echo "$state"; return 0 ;; esac
		case "$state" in FAILED | CANCELLED | BUDGET_EXCEEDED | COMPLETED) echo "run $RUN_ID ended in $state while waiting for $1: $(view | jq -c '.error')" >&2; return 1 ;; esac
		sleep 1
	done
	echo "run $RUN_ID did not reach $1 in time, it is in $(view | jq -r .state)" >&2
	return 1
}

steps_table() {
	view | jq -r '.steps[] | [.step, .iteration, .status, (.detail.model // "-"), (.detail.effort // "-"), (.tokens // 0), (.detail.turns // "-"), (.detail.tool_calls // "-"), (((.duration_ms // 0) / 100 | floor) / 10)] | @tsv' \
		| (printf 'step\titeration\tstatus\tmodel\teffort\ttokens\tturns\ttool calls\tseconds\n'; cat) | column -t -s $'\t'
}

echo "== the stand-in host before the run"
check "the stand-in runs the runner image's claude" "$(on_host claude --version 2>/dev/null || echo 'not a real claude')" "$(docker exec "$runner" claude --version)"

if [ -z "$RUN_ARG" ]; then
	echo "== a run through hc_dispatch with your own token"
	check "the stand-in holds no sandbox yet" "$(on_host sh -c "ls ~/.lab/worktrees 2>/dev/null | wc -l")" "0"
	check "the lab user's home and /tmp hold no Claude Code state yet" "$(claude_state)" ""
	# A run that completed moved the ticket out of the ready list, so the mock is reset first. That would pull the tracker
	# from under a run still open, which may be one a person started on the Start page, so an open run stops this instead.
	open_runs="$(curl -fsS "$SFCT_N8N_URL/webhook/runs" | jq -r '[.[]? | select(.state | IN("COMPLETED", "CANCELLED", "FAILED", "BUDGET_EXCEEDED") | not) | .run_id] | join(" ")')"
	[ -z "$open_runs" ] || { echo "verify: run(s) $open_runs are still open: check one with --run, or cancel them, before starting a new run" >&2; exit 1; }
	curl -fsS -m 30 -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null
	ticket_id="$(curl -fsS "$SFCT_N8N_URL/webhook/tickets" | jq -r --arg t "$TICKET" '.[] | select(.title | startswith($t)) | .id')"
	[ -n "$ticket_id" ] || { echo "verify: the mock tracker does not list $TICKET as ready" >&2; exit 1; }
	store_token
	RUN_ID="$(jq -n --arg t "$ticket_id" --arg h "$HANDLE" --arg m "$MODEL" '{ticket_id: $t, budget_preset: "200k", secret_handle: $h, claude_model: $m, claude_effort: "low"}' \
		| curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' --data-binary @- | jq -r '.run_id // empty')"
	[ -n "$RUN_ID" ] || { echo "verify: POST /webhook/runs returned no run id" >&2; exit 1; }
	echo "run $RUN_ID on $TICKET, $MODEL at low effort"
	# Only a run this script started is cancelled when it stops early. A run named with --run is the person's own.
	trap 'act cancel 2>/dev/null || true' EXIT
else
	RUN_ID="$RUN_ARG"
	echo "== run $RUN_ID, started with your own token"
	view >/dev/null || { echo "verify: n8n has no run $RUN_ID" >&2; exit 1; }
	jq -e '.own_claude_token == true' <<<"$(view)" >/dev/null || { echo "verify: run $RUN_ID was started without a Claude token of its own" >&2; exit 1; }
fi

state="$(wait_for "AWAITING_PLAN_APPROVAL|AWAITING_MR_REVIEW")" || { fail "the run reaches the plan gate"; steps_table; echo "verify: $fails check(s) failed" >&2; exit 1; }
if [ "$state" = AWAITING_PLAN_APPROVAL ]; then
	pass "the run reaches the plan gate"
	check "Preflight ran and passed on the stand-in" "$(view | jq -r '[.steps[] | select(.step == "preflight")] | .[0].status')" "done"
	check "the plan is the model's, not the fake claude's" "$(view | jq -r --arg f "$FAKE_PLAN" '(.gate.plan_md // "") | (length > 0 and (contains($f) | not))')" "true"
	[ -n "$RUN_ARG" ] || check "the plan step names the model the run asked for" "$(view | jq -r '[.steps[] | select(.step == "plan")] | .[0].detail.model')" "$MODEL"
	act approve_plan
	wait_for AWAITING_MR_REVIEW >/dev/null || { fail "the run reaches the MR gate"; steps_table; echo "verify: $fails check(s) failed" >&2; exit 1; }
fi
pass "the run reaches the MR gate"
check "the implement step is done" "$(view | jq -r '[.steps[] | select(.step == "implement")] | last | .status')" "done"
[ -n "$RUN_ARG" ] || check "the implement step names the model the run asked for" "$(view | jq -r '[.steps[] | select(.step == "implement")] | last | .detail.model')" "$MODEL"
iteration="$(view | jq -r '[.steps[] | select(.step == "implement")] | last | .iteration')"
trace="$(curl -fsS "$SFCT_N8N_URL/webhook/run-trace?id=$RUN_ID&step=implement&iteration=$iteration" || true)"
check "the implement session changed files through its own tool calls" "$(jq -r '[.entries[]? | select(.kind == "tool_call" and (.tool | IN("Edit", "Write", "MultiEdit")))] | length > 0' <<<"$trace" 2>/dev/null)" "true"
# The prompt tells the session to run the repo's tests, which the stand-in has pytest for.
check "the implement session ran the repo's tests" "$(jq -r '[.entries[]? | select(.kind == "tool_call" and .tool == "Bash" and (.summary | contains("pytest")))] | length > 0' <<<"$trace" 2>/dev/null)" "true"
echo "its last test run returned: $(jq -r '[.entries[]? | select(.kind == "tool_call" and .tool == "Bash" and (.summary | contains("pytest"))) | .seq] as $runs | [.entries[]? | select(.kind == "tool_result" and .ref == ($runs | last))] | last | .result // "" | split("\n") | map(select(length > 0)) | last // ""' <<<"$trace" 2>/dev/null)"
branch="$(view | jq -r '.mr.branch // empty')"
check "the merge request is open on the mock code host, from the agent's branch" "$(curl -fsS -m 30 -H 'Authorization: Bearer mock-token-not-a-secret' -H 'X-GitHub-Api-Version: 2022-11-28' "${SFCT_MOCK_ADMIN_DIRECT_URL%/_admin}/github/repos/mock/sandbox/pulls?state=open&per_page=100" | jq -r --arg b "$branch" '[.[] | select(.head.ref == $b)] | length')" "1"
changed="$(docker exec -e GIT_CONFIG_GLOBAL=/etc/runner-gitconfig "$runner" git -C /git/repo.git diff --name-only main "$branch" 2>/dev/null || true)"
check "the branch holds the session's change" "$([ -n "$changed" ] && echo true || echo false)" "true"
echo "files the session changed: $(tr '\n' ' ' <<<"$changed")"
steps_table

echo "== check-token-leak.sh on the run, at its MR gate and after it completes"
backends="$(verify_stack_backends)"
if SFCT_TRACKER_BACKEND="${backends%/*}" SFCT_CODEHOST_BACKEND="${backends#*/}" "$SFCT_VERIFY_REPO_ROOT/scripts/check-token-leak.sh" --run "$RUN_ID" --finish; then
	pass "check-token-leak.sh --run --finish passes"
	leak_clean=true
else
	fail "check-token-leak.sh --run --finish failed (exit $?)"
	leak_clean=false
fi
check "the run completed" "$(view | jq -r .state)" "COMPLETED"
trap - EXIT

echo "== the stand-in host after the run"
host_is_clean

# The run's own record goes into the evidence only once the leak check found the token in none of it.
if $leak_clean && [ -n "${SFCT_VERIFY_RUN_DIR:-}" ]; then
	view >"$SFCT_VERIFY_RUN_DIR/data/run.json"
	while read -r step it; do
		curl -fsS "$SFCT_N8N_URL/webhook/run-trace?id=$RUN_ID&step=$step&iteration=$it" >"$SFCT_VERIFY_RUN_DIR/data/trace-$step-$it.json" \
			|| fail "the $step trace of iteration $it could not be kept as evidence"
	done < <(view | jq -r '.steps[] | select(.step == "plan" or .step == "implement") | "\(.step) \(.iteration)"')
fi

if [ "$fails" = 0 ]; then echo "verify: the real-claude dispatch checks passed"; else echo "verify: $fails check(s) failed" >&2; exit 1; fi
