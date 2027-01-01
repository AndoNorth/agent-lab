#!/usr/bin/env bash
# Stops what this skill started: the private chrome-devtools-axi session, the web app's dev server and the isolated
# copy of the stacks. Never touches evidence, never stops anything by name or by port alone, and never touches a stack,
# a project or a server this skill has no record of starting.
# Usage: cleanup.sh [--keep-stack] [--volumes]
#   --keep-stack  stop the browser and the web app only, leave the stacks up for the next run
#   --volumes     also remove the volumes of the stack (its Temporal history, its n8n database and the bare repo).
#                 Without it they stay for the next launch. Either way the images the stack built and the volume that
#                 records its checkout stay, and once the checkout is deleted prune-stale.sh, which every launch.sh
#                 runs, removes what is left
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

keep_stack=0 volumes=""
for arg in "$@"; do
	case "$arg" in
		--keep-stack) keep_stack=1 ;;
		--volumes) volumes="-v" ;;
		*) echo "cleanup: unknown flag $arg" >&2; exit 2 ;;
	esac
done

chrome-devtools-axi stop >/dev/null 2>&1 && echo "cleanup: stopped chrome-devtools-axi session $CHROME_DEVTOOLS_AXI_SESSION"

if [ -f "$SFCT_VERIFY_WEB_PIDFILE" ]; then
	pid="$(cat "$SFCT_VERIFY_WEB_PIDFILE")"
	# The pidfile holds the setsid leader, so its group is the whole dev-server tree. A pid that is not a group leader
	# is not the process this skill started (the number was reused), so it is left alone.
	if kill -0 "$pid" 2>/dev/null && [ "$(ps -o pgid= -p "$pid" | tr -d ' ')" = "$pid" ]; then
		kill -- "-$pid" 2>/dev/null
		for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
		kill -0 "$pid" 2>/dev/null && kill -9 -- "-$pid" 2>/dev/null
		echo "cleanup: stopped the web app, process group $pid"
	fi
	rm -f "$SFCT_VERIFY_WEB_PIDFILE"
fi

if [ "$keep_stack" = 1 ]; then
	echo "cleanup: stacks left up (--keep-stack)"
elif verify_stack_is_ours; then
	# stack.sh names only this checkout's projects, through the suffix.
	# The profile the record names. A live stack is stopped with the live profile's env files, which the sandbox skill finds.
	profile="$(_verify_env_value "$SFCT_VERIFY_OWNED_FILE" profile)"
	if [ "${profile:-mock}" = live ]; then
		export SFCT_VERIFY_PROFILE=live
		unset SFCT_N8N_ENV_FILE SFCT_AGENT_ENV_FILE
		source "$SFCT_VERIFY_SKILLS_ROOT/verify-sfct-sandbox/live-env.sh"
	fi
	"$SFCT_VERIFY_REPO_ROOT/scripts/stack.sh" "${profile:-mock}" down 2>&1 | "$SFCT_VERIFY_SKILL_DIR/scripts/secrets.sh"
	if verify_projects_exist; then
		echo "cleanup: containers of $(verify_projects | tr ' ' ',') are still there, look at 'docker ps -a'" >&2
	else
		rm -f "$SFCT_VERIFY_OWNED_FILE"
		echo "cleanup: stopped the stacks of $SFCT_STACK_SUFFIX"
		if [ -n "$volumes" ]; then
			# Not the checkout record: without it nothing says whose the images left behind are, and they would never go.
			for project in $(verify_projects); do
				docker volume ls -q --filter "label=com.docker.compose.project=$project" | xargs -r docker volume rm >/dev/null
			done
			echo "cleanup: removed the volumes of $(verify_projects | tr ' ' ',')"
			# The key belongs to the n8n volume just removed, and only this suffix's file goes.
			rm -f "$(verify_n8n_key_file)" "$(verify_n8n_mcp_token_file)" && echo "cleanup: removed the n8n API key file of $SFCT_STACK_SUFFIX"
		fi
	fi
elif verify_projects_exist; then
	echo "cleanup: the compose projects of $SFCT_STACK_SUFFIX exist but this skill did not start them, left alone"
else
	echo "cleanup: no stack started by this skill for $SFCT_STACK_SUFFIX"
fi

echo "cleanup: evidence kept in $SFCT_VERIFY_EVIDENCE_DIR"
