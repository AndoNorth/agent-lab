#!/usr/bin/env bash
# Two runs through hc_dispatch against the stand-in dispatch host, then the token leak check:
#   - the host holds a clone of this checkout's HEAD, and each run's first job builds the workspace from it
#   - the first run is started with a dummy Claude token through the secret handle path, passes Preflight, stops at the plan
#     gate with the fake claude's plan, and after approval stops at the MR gate with the fake claude's edit on the branch
#   - the run asks for the haiku alias, and its plan and implement steps record the model id the session reported, and
#     the plan step its turns and the tool calls its trace holds
#   - while the first run's plan and implement sessions run, their worktree, branch and hc session carry the run id and a
#     per-attempt suffix, and the session shell leads its own process group
#   - the first run's workspace build is pinned at the clone's HEAD it started from
#   - the run's run.json names the layer and commit of its workspace build, and the agent of its plan and implement steps
#   - the clone then moves on, and a second run builds the newer HEAD and gets its own pin, while the first run's pin and
#     its build stay as they were
#   - hc on the runner is paired with the stand-in, and after the runs the host holds no sandbox, branch, session or staged file,
#     and no state of Claude Code's in the lab user's home or /tmp
#   - the repo's workspace-template/ is byte for byte what git holds, because the host works on its own copy
#   - scripts/check-token-leak.sh passes with the hc harness
# Usage: verify.sh                           the fake claude, with a dummy token
#        verify.sh --real-claude [--run ID]  real-claude.sh: the runner image's claude, with your own token
#        verify.sh --bash-sandbox            bash-sandbox.sh: the runner image's claude and a scripted API, with no token
set -euo pipefail
case " $* " in
	*" --real-claude "*) exec "$(dirname "${BASH_SOURCE[0]}")/real-claude.sh" "$@" ;;
	" --bash-sandbox ") exec "$(dirname "${BASH_SOURCE[0]}")/bash-sandbox.sh" ;;
esac
[ $# -eq 0 ] || { echo "verify: unknown arguments '$*' (the dispatch domain takes --real-claude [--run ID] or --bash-sandbox)" >&2; exit 2; }
source "$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts/env.sh"

[ "$(verify_stack_dispatch)" = 1 ] || { echo "verify: the stack was not started with --dispatch, run launch.sh --dispatch (run.sh dispatch does)" >&2; exit 1; }
[ "$(verify_stack_claude)" = fake ] || { echo "verify: the stand-in runs the real claude, which refuses a dummy token: run launch.sh --dispatch to put the fake back (run.sh dispatch does)" >&2; exit 1; }
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh"
[ -n "$runner" ] && [ -n "$host" ] || { echo "verify: no agent-runner or dispatch-host container for $SFCT_STACK_SUFFIX" >&2; exit 1; }
SOURCE=/home/lab/agent-lab
PINS="$WORKSPACE/.git/sfct-runs"
# The full commit of the clone's HEAD, the run's pin (a commit of the workspace copy) and the subject of a commit there.
host_head() { on_host git -C "$SOURCE" rev-parse HEAD; }
pin_of() { on_host cat "$PINS/$1" 2>/dev/null || true; }
subject_of() { on_host git -C "$WORKSPACE" log -1 --format=%s "$1"; }
build_of() { echo "build: workspace-template and agent-lab layer at ${1:0:12}"; }
start_run() { # starts a run on the ticket, with a new secret handle for the dummy token, and sets RUN_ID
	local handle
	handle="$(jq -n --arg v "$DUMMY" '{value: $v, uses: 20, ttl_s: 3600}' | curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/secrets" -H 'Content-Type: application/json' --data-binary @- | jq -r '.handle // empty')"
	[ -n "$handle" ] || { echo "verify: POST /webhook/secrets returned no handle" >&2; exit 1; }
	RUN_ID="$(jq -n --arg t "$TICKET_ID" --arg h "$handle" '{ticket_id: $t, budget_preset: "100k", secret_handle: $h, claude_model: "haiku", claude_effort: "low"}' \
		| curl -fsS -m 30 -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' --data-binary @- | jq -r '.run_id // empty')"
	[ -n "$RUN_ID" ] || { echo "verify: POST /webhook/runs returned no run id" >&2; exit 1; }
	echo "run $RUN_ID on ticket $TICKET_ID"
}

on_host sh -c 'mkdir -p /home/lab/.lab/verify && rm -f /home/lab/.lab/verify/sightings.jsonl'
curl -fsS -m 30 -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/reset" >/dev/null
for id in $(curl -fsS "$SFCT_N8N_URL/webhook/runs" | jq -r '.[]? | select(.state | IN("COMPLETED","CANCELLED") | not) | .run_id'); do
	curl -fsS -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null
done
before="$(git -C "$SFCT_VERIFY_REPO_ROOT" status --porcelain -- workspace-template)"
DUMMY="sk-ant-oat01-DUMMY$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24 || true)"
TICKET_ID="$(curl -fsS "$SFCT_N8N_URL/webhook/tickets" | jq -r '.[] | select(.title | startswith("HOOK-102")) | .id')"
HEAD_A="$(git -C "$SFCT_VERIFY_REPO_ROOT" rev-parse HEAD)"

echo "== the stand-in host before the run"
check "the stand-in's workspace is a git copy with its own commit" "$(on_host git -C "$WORKSPACE" log --format=%s -1)" "workspace template copy"
check "the stand-in holds no sandbox yet" "$(on_host sh -c "ls ~/.lab/worktrees 2>/dev/null | wc -l")" "0"
check "the stand-in's clone is at this checkout's HEAD" "$(host_head)" "$HEAD_A"
check "the lab user's home and /tmp hold no Claude Code state yet" "$(claude_state)" ""

echo "== a run through hc_dispatch with a dummy token"
start_run
RUN_A="$RUN_ID"
trap 'act cancel 2>/dev/null || true' EXIT

wait_state AWAITING_PLAN_APPROVAL || { fail "the run reaches the plan gate"; echo "verify: $fails check(s) failed"; exit 1; }
pass "the run reaches the plan gate"
check "Preflight ran and passed on the stand-in" "$(view | jq -r '[.steps[] | select(.step == "preflight")] | .[0].status')" "done"
check "the plan on the gate is the fake claude's" "$(view | jq -r '.gate.plan_md | contains("Add a line saying the change was made")')" "true"
# The run asked for the alias, and the session names the model id the alias resolved to.
check "the plan step names the model id the session reported, not the alias" "$(view | jq -r '[.steps[] | select(.step == "plan")] | .[0].detail.model')" "claude-haiku-5-5"
check "the plan step records its turns" "$(view | jq -r '[.steps[] | select(.step == "plan")] | .[0].detail.turns // 0 | . > 0')" "true"
plan_calls="$(curl -fsS "$SFCT_N8N_URL/webhook/run-trace?id=$RUN_ID&step=plan&iteration=1" | jq -r '[.entries[]? | select(.kind == "tool_call")] | length')"
check "the plan trace holds a tool call" "$([ "${plan_calls:-0}" -gt 0 ] && echo true || echo false)" "true"
check "the plan step records the tool calls its trace holds" "$(view | jq -r '[.steps[] | select(.step == "plan")] | .[0].detail.tool_calls // 0')" "$plan_calls"
PIN_A="$(pin_of "$RUN_A")"
check "the first run's build is pinned at the clone's HEAD it started from" "$(subject_of "$PIN_A")" "$(build_of "$HEAD_A")"
act approve_plan
wait_state AWAITING_MR_REVIEW || { fail "the run reaches the MR gate"; echo "verify: $fails check(s) failed"; exit 1; }
pass "the run reaches the MR gate"
check "the implement step is done" "$(view | jq -r '[.steps[] | select(.step == "implement")] | .[0].status')" "done"
check "the implement step names the model id the session reported" "$(view | jq -r '[.steps[] | select(.step == "implement")] | .[0].detail.model')" "claude-haiku-5-5"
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
# The run's end record names the workspace build its first job ran in and the agent each step's pipeline names.
record="$(curl -fsS -m 30 "$SFCT_N8N_URL/webhook/run-artifact?id=$RUN_A&name=run.json" | jq -r '.content // empty')"
check "run.json names the layer of the run's workspace" "$(jq -r '.workspace.layer' <<<"$record")" "agent-lab"
check "run.json names the clone's HEAD the workspace was built from" "$(jq -r '.workspace.commit' <<<"$record")" "$HEAD_A"
check "run.json holds the workspace's tool inventory" "$(jq -r '(.workspace.inventory.agents | index("worker")) != null and .workspace.inventory.guard_patterns > 0' <<<"$record")" "true"
check "run.json gives the plan and implement steps the agent their pipeline names" "$(jq -r '[.steps[] | select(.step == "plan" or .step == "implement") | .agent] | unique | join(",")' <<<"$record")" "worker"
check "run.json gives the implement step its tool_use, with the fake claude's Edit call counted" "$(jq -r '[.steps[] | select(.step == "implement") | .tool_use.calls.Edit] | map(. // 0) | max' <<<"$record")" "1"

echo "== the names the first run's sessions had on the stand-in"
sightings="$(on_host cat /home/lab/.lab/verify/sightings.jsonl)"
check "the fake claude ran twice for the run, once for the plan and once for the implement step" "$(jq -s 'length' <<<"$sightings")" "2"
for step in plan implement; do
	seen="$(jq -c --arg p "/home/lab/.lab/worktrees/$RUN_A/$step-1-" 'select(.cwd | startswith($p))' <<<"$sightings")"
	attempt="$(jq -r '.cwd | split("-") | last' <<<"$seen")"
	job="$RUN_A-$step-1"
	check "the $step session's worktree is ~/.lab/worktrees/<run_id>/$step-1-<attempt>" "$(jq -r '.cwd' <<<"$seen")" "/home/lab/.lab/worktrees/$RUN_A/$step-1-$attempt"
	check "the $step session's branch is run/<job_id>-<attempt>" "$(jq -r '.branch' <<<"$seen")" "run/$job-$attempt"
	check "the $step hc session is sfct-<run id's last 8>-$step-1-<attempt> (hc allows 32 characters, so not the whole job id)" "$(jq -r --arg n "sfct-${RUN_A: -8}-$step-1-$attempt" '.sessions | index($n) != null' <<<"$seen")" "true"
	check "the $step session runs as its own process-group leader on this host, which has no user service manager" "$(jq -r '.root_pgrp == .root_pid' <<<"$seen")" "true"
done
check "the two steps have different attempt suffixes" "$(jq -s '[.[].cwd | split("-") | last] | unique | length' <<<"$sightings")" "2"

echo "== the stand-in host after the first run"
host_is_clean

echo "== a second run after the clone moves on"
# A file the agent-lab layer lays into the copy, so the new HEAD builds a different workspace. An empty commit would
# build the same files, and the build would make no new commit.
on_host sh -c "cd $SOURCE && printf '%s\n' 'the second run builds this file' > workspaces/agent-lab/verify-marker.txt && git add workspaces/agent-lab/verify-marker.txt && git -c user.name=lab -c user.email=lab@localhost commit -q -m 'verify: a second commit for the run-start build'"
HEAD_B="$(host_head)"
check "the clone moved on to a new HEAD" "$([ "$HEAD_B" != "$HEAD_A" ] && echo true || echo false)" "true"
start_run
RUN_B="$RUN_ID"
trap 'act cancel 2>/dev/null || true' EXIT

wait_state AWAITING_PLAN_APPROVAL || { fail "the second run reaches the plan gate"; echo "verify: $fails check(s) failed"; exit 1; }
PIN_B="$(pin_of "$RUN_B")"
check "the second run's build is pinned at the clone's new HEAD" "$(subject_of "$PIN_B")" "$(build_of "$HEAD_B")"
check "the two runs have different pins" "$([ "$PIN_A" != "$PIN_B" ] && echo true || echo false)" "true"
check "the second run's workspace holds the file from the clone's new HEAD" "$(on_host git -C "$WORKSPACE" show "$PIN_B:verify-marker.txt" 2>/dev/null)" "the second run builds this file"
check "the first run's workspace does not hold that file" "$(on_host git -C "$WORKSPACE" show "$PIN_A:verify-marker.txt" 2>/dev/null || echo absent)" "absent"
check "the first run's pin is unchanged by the second run" "$(pin_of "$RUN_A")" "$PIN_A"
check "the first run's build is still the one it started from" "$(subject_of "$PIN_A")" "$(build_of "$HEAD_A")"
act cancel
for _ in $(seq 1 60); do [ "$(view | jq -r .state)" = CANCELLED ] && break; sleep 1; done
check "the second run is cancelled at its plan gate" "$(view | jq -r .state)" "CANCELLED"
trap - EXIT

echo "== the stand-in host after both runs"
host_is_clean
check "the host's copy is clean, at the build of the clone's latest HEAD" "$(on_host git -C "$WORKSPACE" status --porcelain | wc -l) $(subject_of HEAD)" "0 $(build_of "$HEAD_B")"
check "the DUMMY token was never written anywhere on the host" "$(docker exec "$host" sh -c 'grep -rIl -F -- "$1" /home /run /tmp /var 2>/dev/null | wc -l' _ "$DUMMY")" "0"
check "workspace-template/ in this checkout is unchanged" "$(git -C "$SFCT_VERIFY_REPO_ROOT" status --porcelain -- workspace-template)" "$before"

echo "== check-token-leak.sh with the hc harness"
if SFCT_CODEHOST_BACKEND=github "$SFCT_VERIFY_REPO_ROOT/scripts/check-token-leak.sh"; then pass "check-token-leak.sh passes"; else fail "check-token-leak.sh failed (exit $?)"; fi

if [ "$fails" = 0 ]; then echo "verify: the dispatch checks passed"; else echo "verify: $fails check(s) failed" >&2; exit 1; fi
