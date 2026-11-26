#!/usr/bin/env bash
# Brings this checkout's isolated copy of the stacks up (scripts/stack.sh with a suffix and spare ports) and waits until
# it is usable. It never touches a stack it did not start: a compose project or a port that is in use without this
# skill's record of starting it makes the script stop and say so.
#
# Usage: launch.sh [--backends local] [--tracker <backend>] [--codehost <backend>] [--web]
#   --backends local   the file tracker and the local code host (no account), the same as --tracker file --codehost local
#   --tracker/--codehost  any backend stack.sh takes, github by default, which the mock profile serves with fakes
#   --web              also start the web app's dev server on its own port, proxied to this copy's n8n
# Switching the backends of a running copy recreates its Temporal volume, and stack.sh refuses while a run is open.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

tracker=github codehost=github web=0
while [ $# -gt 0 ]; do
	case "$1" in
		--backends) [ "${2:-}" = local ] || { echo "launch: --backends takes 'local'" >&2; exit 2; }; tracker=file codehost=local; shift ;;
		--tracker) tracker="${2:?--tracker needs a backend}"; shift ;;
		--codehost) codehost="${2:?--codehost needs a backend}"; shift ;;
		--web) web=1 ;;
		*) echo "launch: unknown flag $1" >&2; exit 2 ;;
	esac
	shift
done

die() { echo "launch: $*" >&2; exit 1; }
docker info >/dev/null 2>&1 || die "the docker daemon does not answer"
command -v jq >/dev/null || die "jq is required"
mkdir -p "$AIATM_VERIFY_STACK_DIR"

# A random value for a secret the stack needs. It stays in the gitignored evidence directory.
make_env_files() {
	[ -f "$AIATM_N8N_ENV_FILE" ] && [ -f "$AIATM_AGENT_ENV_FILE" ] && return 0
	local key
	key="$(openssl rand -hex 24)"
	(
		umask 077
		cp "$AIATM_VERIFY_REPO_ROOT/stacks/n8n/.env.example" "$AIATM_N8N_ENV_FILE"
		cp "$AIATM_VERIFY_REPO_ROOT/stacks/ticket-agent/.env.example" "$AIATM_AGENT_ENV_FILE"
		sed -i "s/^AIATM_INTEGRATION_KEY=.*/AIATM_INTEGRATION_KEY=$key/; s/^N8N_ENCRYPTION_KEY=.*/N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)/; s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 16)/; s/^POSTGRES_NON_ROOT_PASSWORD=.*/POSTGRES_NON_ROOT_PASSWORD=$(openssl rand -hex 16)/" "$AIATM_N8N_ENV_FILE"
		sed -i "s/^AIATM_INTEGRATION_KEY=.*/AIATM_INTEGRATION_KEY=$key/; s/^AIATM_REDEEM_KEY=.*/AIATM_REDEEM_KEY=$(openssl rand -hex 24)/" "$AIATM_AGENT_ENV_FILE"
	)
	echo "launch: made $AIATM_N8N_ENV_FILE and $AIATM_AGENT_ENV_FILE with fresh random keys"
}

[ "$AIATM_VERIFY_PROFILE" = mock ] || die "AIATM_VERIFY_PROFILE=$AIATM_VERIFY_PROFILE: only the sandbox skill drives a live stack, through scripts/live-pass.sh"

# Ownership: either this skill recorded the stack, or nothing of it may exist yet.
if ! verify_stack_is_ours; then
	if verify_projects_exist; then
		die "compose project $(verify_projects | tr ' ' '/') has containers this skill did not start. Pick another AIATM_VERIFY_ID, or stop them yourself."
	fi
	while read -r name port; do
		if verify_port_busy "$port"; then
			die "port $port ($name) is in use by pid $(verify_port_owner "$port"), which this skill did not start. Set AIATM_VERIFY_PORT_BASE to another block of ten ports."
		fi
	done < <(verify_ports)
fi
make_env_files
export AIATM_INTEGRATION_KEY
AIATM_INTEGRATION_KEY="$(_verify_env_value "$AIATM_N8N_ENV_FILE" AIATM_INTEGRATION_KEY)"

healthy() {
	[ "$(curl -fs -m 5 "$AIATM_N8N_URL/webhook/profile" 2>/dev/null | jq -r '.tracker + "/" + .codehost' 2>/dev/null)" = "$tracker/$codehost" ]
}

if verify_stack_is_ours && [ "$(verify_stack_backends)" = "$tracker/$codehost" ] && healthy; then
	echo "launch: reusing the stack this skill already started (tracker $tracker, code host $codehost)"
else
	# A key file with no n8n volume belongs to a database that is gone (volumes removed by hand, or by an older
	# cleanup.sh), and stack.sh would reuse it and fail on the new n8n. It is this suffix's own file, so it goes.
	if [ -e "$(verify_n8n_key_file)" ] && ! verify_n8n_volume_exists; then
		rm -f "$(verify_n8n_key_file)"
		echo "launch: removed the stale n8n API key file $(verify_n8n_key_file): no n8n volume exists for $AIATM_STACK_SUFFIX, so stack.sh makes a new owner and key"
	fi
	# Recorded before the start, so a start that fails half way is still ours to stop.
	printf 'id=%s\nrepo=%s\nprofile=mock\ntracker=%s\ncodehost=%s\nports=%s\nstarted=%s\n' "$AIATM_VERIFY_ID" "$AIATM_VERIFY_REPO_ROOT" \
		"$tracker" "$codehost" "$AIATM_VERIFY_PORT_BASE" "$(date +%s)" >"$AIATM_VERIFY_OWNED_FILE"
	echo "launch: stack.sh mock up (suffix $AIATM_STACK_SUFFIX, n8n on $AIATM_N8N_URL, tracker $tracker, code host $codehost)"
	AIATM_TRACKER_BACKEND="$tracker" AIATM_CODEHOST_BACKEND="$codehost" \
		"$AIATM_VERIFY_REPO_ROOT/scripts/stack.sh" mock up 2>&1 | "$AIATM_VERIFY_SKILL_DIR/scripts/secrets.sh" | tee "$AIATM_VERIFY_STACK_DIR/launch.log"
	[ "${PIPESTATUS[0]}" = 0 ] || die "stack.sh mock up failed, see $AIATM_VERIFY_STACK_DIR/launch.log"
	for _ in $(seq 1 60); do healthy && break; sleep 1; done
	healthy || die "n8n at $AIATM_N8N_URL does not answer /webhook/profile with tracker $tracker and code host $codehost"
fi

if [ "$web" = 1 ]; then
	if [ -f "$AIATM_VERIFY_WEB_PIDFILE" ] && kill -0 "$(cat "$AIATM_VERIFY_WEB_PIDFILE")" 2>/dev/null; then
		echo "launch: reusing the web app this skill already started on $AIATM_VERIFY_WEB_URL"
	else
		verify_port_busy "$AIATM_VERIFY_WEB_PORT" && die "port $AIATM_VERIFY_WEB_PORT (web) is in use by pid $(verify_port_owner "$AIATM_VERIFY_WEB_PORT"), which this skill did not start"
		[ -x "$AIATM_VERIFY_REPO_ROOT/web/node_modules/.bin/vp" ] || die "web/node_modules is missing: run 'cd web && npm ci'"
		# setsid gives the server its own process group, so cleanup.sh can stop the whole tree.
		(
			cd "$AIATM_VERIFY_REPO_ROOT/web"
			AIATM_N8N_PROXY="$AIATM_N8N_URL" setsid node_modules/.bin/vp dev --port "$AIATM_VERIFY_WEB_PORT" --strictPort \
				>"$AIATM_VERIFY_WEB_LOG" 2>&1 &
			echo $! >"$AIATM_VERIFY_WEB_PIDFILE"
		)
		echo "launch: started the web app, pid $(cat "$AIATM_VERIFY_WEB_PIDFILE"), log $AIATM_VERIFY_WEB_LOG"
	fi
	for _ in $(seq 1 60); do
		curl -fs -m 3 "$AIATM_VERIFY_WEB_URL/" 2>/dev/null | grep -q '<div id="root"' && break
		kill -0 "$(cat "$AIATM_VERIFY_WEB_PIDFILE")" 2>/dev/null || { tail -20 "$AIATM_VERIFY_WEB_LOG" >&2; die "the web app exited early"; }
		sleep 1
	done
	curl -fs -m 3 "$AIATM_VERIFY_WEB_URL/" | grep -q '<div id="root"' || die "the web app does not answer on $AIATM_VERIFY_WEB_URL"
	[ "$(curl -fs -m 10 "$AIATM_VERIFY_WEB_URL/webhook/profile" | jq -r .profile)" = "$AIATM_VERIFY_PROFILE" ] \
		|| die "the web app's /webhook proxy does not reach this copy's n8n"
fi
echo "launch: ready, n8n $AIATM_N8N_URL$([ "$web" = 1 ] && echo ", web $AIATM_VERIFY_WEB_URL")"
