# shellcheck shell=bash
# Sourced by the sandbox skill's scripts after verify-sfct-shared/scripts/env.sh, with SFCT_VERIFY_PROFILE=live. The live profile has no stand-in for the
# owner's real token, so it reads the owner's own env files: this checkout's first, then the main checkout's, which is
# where a git worktree keeps its gitignored files. Only the paths are exported, never a value.
_live_main_root="$(git -C "$SFCT_VERIFY_REPO_ROOT" worktree list --porcelain | awk 'NR==1{print $2}')"
_live_find() { # <relative path>
	local root
	for root in "$SFCT_VERIFY_REPO_ROOT" "$_live_main_root"; do
		[ -f "$root/$1" ] && { echo "$root/$1"; return; }
	done
}
if [ "$SFCT_VERIFY_PROFILE" = live ]; then
	SFCT_N8N_ENV_FILE="${SFCT_N8N_ENV_FILE:-$(_live_find stacks/n8n/.env)}"
	SFCT_AGENT_ENV_FILE="${SFCT_AGENT_ENV_FILE:-$(_live_find stacks/ticket-agent/.env)}"
	export SFCT_N8N_ENV_FILE SFCT_AGENT_ENV_FILE
fi
