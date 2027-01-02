# shellcheck shell=bash
# Sourced by verify.sh and real-claude.sh, after verify-sfct-shared's env.sh. The run is driven through the web app's own
# n8n webhooks, and the stand-in's commands run as its lab user, the one hc dispatches as. The caller sets RUN_ID.

fails=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
check() { # <description> <observed> <expected>
	if [ "$2" = "$3" ]; then pass "$1"; else fail "$1: expected '$3', observed '$2'"; fi
}

runner="$(verify_runner_container)"
host="$(verify_dispatch_container)"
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

# Where Claude Code keeps its state for a session when nothing points it elsewhere: .claude.json and .claude in the home
# folder and claude-<uid> in the temp folder. The fake claude writes there too unless the session points it into the sandbox.
# A real session with Bash leaves .claude/bridge-spawn as an empty folder its bubblewrap sandbox mounts over, so in .claude
# only files count.
claude_state() { on_host sh -c 'find "$HOME" -maxdepth 1 -name ".claude*" ! -name .claude; find "$HOME/.claude" -type f 2>/dev/null; find /tmp -maxdepth 1 \( -name "claude-*" -o -name "sfct-*" \)' | sort | tr '\n' ' '; }

# What a finished run must leave on the stand-in: nothing of its own.
host_is_clean() {
	check "no sandbox directory is left" "$(on_host sh -c "ls ~/.lab/worktrees 2>/dev/null | wc -l")" "0"
	check "no worktree is left on the host's repo" "$(on_host git -C "$WORKSPACE" worktree list | wc -l)" "1"
	check "no run branch is left on the host's repo" "$(on_host git -C "$WORKSPACE" branch --list 'run/*' | wc -l)" "0"
	check "no staged token or prompt file is left" "$(on_host sh -c 'ls "$XDG_RUNTIME_DIR" | grep -c -E "\.(tok|prompt)$" || true')" "0"
	check "no hc session is left" "$(on_host hc ls --all | jq -r '.terminals // . | length')" "0"
	check "no Claude Code state is left in the lab user's home or /tmp" "$(claude_state)" ""
}
