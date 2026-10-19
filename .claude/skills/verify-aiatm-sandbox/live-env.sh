# shellcheck shell=bash
# Sourced by the sandbox skill's scripts after verify-aiatm-shared/scripts/env.sh, with AIATM_VERIFY_PROFILE=live. The live profile has no stand-in for the
# owner's real token, so it reads the owner's own env files: this checkout's first, then the main checkout's, which is
# where a git worktree keeps its gitignored files. Only the paths are exported, never a value.
_live_main_root="$(git -C "$AIATM_VERIFY_REPO_ROOT" worktree list --porcelain | awk 'NR==1{print $2}')"
_live_find() { # <relative path>
	local root
	for root in "$AIATM_VERIFY_REPO_ROOT" "$_live_main_root"; do
		[ -f "$root/$1" ] && { echo "$root/$1"; return; }
	done
}
if [ "$AIATM_VERIFY_PROFILE" = live ]; then
	AIATM_N8N_ENV_FILE="${AIATM_N8N_ENV_FILE:-$(_live_find stacks/n8n/.env)}"
	AIATM_AGENT_ENV_FILE="${AIATM_AGENT_ENV_FILE:-$(_live_find stacks/ticket-agent/.env)}"
	export AIATM_N8N_ENV_FILE AIATM_AGENT_ENV_FILE
fi
