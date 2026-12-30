#!/usr/bin/env bash
# Brings this checkout's isolated copy of the stacks up (scripts/stack.sh with a suffix and spare ports) and waits until
# it is usable. It never touches a stack it did not start: a compose project or a port that is in use without this
# skill's record of starting it makes the script stop and say so.
#
# Usage: launch.sh [--backends local] [--tracker <backend>] [--codehost <backend>] [--web] [--dispatch [--real-claude]]
#   --backends local   the file tracker and the local code host (no account), the same as --tracker file --codehost local
#   --tracker/--codehost  any backend stack.sh takes, github by default, which the mock profile serves with fakes
#   --web              also start the web app's dev server on its own port, proxied to this copy's n8n
#   --dispatch         also start the stand-in dispatch host (sshd, git, hc and a fake claude in a container, with a throwaway
#                      git copy of workspace-template/) and run the agent through hc_dispatch against it. It needs no account
#                      and no Claude token. The key the runner uses is made in the evidence directory, never outside it.
#                      Without the flag the copy runs the fake harness again, and a dispatch host left from before is removed
#   --real-claude      with --dispatch: the stand-in runs the runner image's own claude instead of the fake, so a run needs a
#                      person's own Claude token and spends it. Without the flag a dispatch launch puts the fake back. Either
#                      switch recreates the stand-in and the runner
# Switching the backends of a running copy recreates its Temporal volume, and stack.sh refuses while a run is open.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

tracker=github codehost=github web=0 dispatch=0 claude=fake
while [ $# -gt 0 ]; do
	case "$1" in
		--backends) [ "${2:-}" = local ] || { echo "launch: --backends takes 'local'" >&2; exit 2; }; tracker=file codehost=local; shift ;;
		--tracker) tracker="${2:?--tracker needs a backend}"; shift ;;
		--codehost) codehost="${2:?--codehost needs a backend}"; shift ;;
		--web) web=1 ;;
		--dispatch) dispatch=1 ;;
		--real-claude) claude=real ;;
		*) echo "launch: unknown flag $1" >&2; exit 2 ;;
	esac
	shift
done

die() { echo "launch: $*" >&2; exit 1; }
[ "$claude" = fake ] || [ "$dispatch" = 1 ] || die "--real-claude names the claude of the stand-in dispatch host, so it needs --dispatch"
docker info >/dev/null 2>&1 || die "the docker daemon does not answer"
command -v jq >/dev/null || die "jq is required"
mkdir -p "$SFCT_VERIFY_STACK_DIR"

# A random value for a secret the stack needs. It stays in the gitignored evidence directory.
make_env_files() {
	[ -f "$SFCT_N8N_ENV_FILE" ] && [ -f "$SFCT_AGENT_ENV_FILE" ] && return 0
	local key
	key="$(openssl rand -hex 24)"
	(
		umask 077
		cp "$SFCT_VERIFY_REPO_ROOT/stacks/n8n/.env.example" "$SFCT_N8N_ENV_FILE"
		cp "$SFCT_VERIFY_REPO_ROOT/stacks/ticket-agent/.env.example" "$SFCT_AGENT_ENV_FILE"
		sed -i "s/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=$key/; s/^N8N_ENCRYPTION_KEY=.*/N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)/; s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 16)/; s/^POSTGRES_NON_ROOT_PASSWORD=.*/POSTGRES_NON_ROOT_PASSWORD=$(openssl rand -hex 16)/" "$SFCT_N8N_ENV_FILE"
		sed -i "s/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=$key/; s/^SFCT_REDEEM_KEY=.*/SFCT_REDEEM_KEY=$(openssl rand -hex 24)/" "$SFCT_AGENT_ENV_FILE"
	)
	echo "launch: made $SFCT_N8N_ENV_FILE and $SFCT_AGENT_ENV_FILE with fresh random keys"
}

[ "$SFCT_VERIFY_PROFILE" = mock ] || die "SFCT_VERIFY_PROFILE=$SFCT_VERIFY_PROFILE: only the sandbox skill drives a live stack, through scripts/live-pass.sh"

# Ownership: either this skill recorded the stack, or nothing of it may exist yet.
if ! verify_stack_is_ours; then
	if verify_projects_exist; then
		die "compose project $(verify_projects | tr ' ' '/') has containers this skill did not start. Pick another SFCT_VERIFY_ID, or stop them yourself."
	fi
	while read -r name port; do
		if verify_port_busy "$port"; then
			die "port $port ($name) is in use by pid $(verify_port_owner "$port"), which this skill did not start. Set SFCT_VERIFY_PORT_BASE to another block of ten ports."
		fi
	done < <(verify_ports)
fi
make_env_files
export SFCT_INTEGRATION_KEY
SFCT_INTEGRATION_KEY="$(_verify_env_value "$SFCT_N8N_ENV_FILE" SFCT_INTEGRATION_KEY)"

healthy() {
	[ "$(curl -fs -m 5 "$SFCT_N8N_URL/webhook/profile" 2>/dev/null | jq -r '.tracker + "/" + .codehost' 2>/dev/null)" = "$tracker/$codehost" ]
}

# The runner's key for the stand-in host. stack.sh mounts it and the host accepts its .pub, so it is made once, here,
# with the evidence, and never in the owner's ~/.ssh.
if [ "$dispatch" = 1 ]; then
	command -v ssh-keygen >/dev/null || die "ssh-keygen is required for --dispatch"
	mkdir -p "$SFCT_VERIFY_STACK_DIR/dispatch"
	[ -f "$SFCT_VERIFY_DISPATCH_KEY" ] || ssh-keygen -q -t ed25519 -N '' -C "sfct-verify-dispatch$SFCT_STACK_SUFFIX" -f "$SFCT_VERIFY_DISPATCH_KEY"
	chmod 600 "$SFCT_VERIFY_DISPATCH_KEY"
	export SFCT_MOCK_DISPATCH_KEY="$SFCT_VERIFY_DISPATCH_KEY" SFCT_DISPATCH_CLAUDE="$claude"
fi
# A dispatch host of an earlier launch is removed when this one runs without --dispatch: its profile is off, so
# stack.sh would leave it running beside a runner that no longer uses it. Only this suffix's own project is searched.
if [ "$dispatch" = 0 ] && verify_stack_is_ours && [ -n "$(verify_dispatch_container)" ]; then
	docker rm -f "$(verify_dispatch_container)" >/dev/null
	echo "launch: removed the dispatch host of an earlier launch"
fi

# A reused stack must have a healthy host too: after a Docker restart the host stays stopped (restart "no"), and stack.sh up
# starts that same container again, which keeps the host keys the runner has already trusted.
dispatch_ok() { [ "$dispatch" = 0 ] || [ "$(docker inspect -f '{{.State.Health.Status}}' "$(verify_dispatch_container)" 2>/dev/null)" = healthy ]; }

# A switch between the fake and the real claude rebuilds the stand-in, and the new container has new host keys. The runner
# keeps the old ones in its own filesystem and would refuse the host, so both go and stack.sh creates them again.
if [ "$dispatch" = 1 ] && verify_stack_is_ours && [ -n "$(verify_dispatch_container)" ] && [ "$(verify_stack_claude)" != "$claude" ]; then
	docker rm -f "$(verify_dispatch_container)" $(verify_runner_container) >/dev/null
	echo "launch: removed the dispatch host and the runner, to switch the stand-in's claude from $(verify_stack_claude) to $claude"
fi

if verify_stack_is_ours && [ "$(verify_stack_backends)" = "$tracker/$codehost" ] && [ "$(verify_stack_dispatch)" = "$dispatch" ] && [ "$(verify_stack_claude)" = "$claude" ] && dispatch_ok && healthy; then
	echo "launch: reusing the stack this skill already started (tracker $tracker, code host $codehost)"
else
	# A key file with no n8n volume belongs to a database that is gone (volumes removed by hand, or by an older
	# cleanup.sh), and stack.sh would reuse it and fail on the new n8n. It is this suffix's own file, so it goes.
	if [ -e "$(verify_n8n_key_file)" ] && ! verify_n8n_volume_exists; then
		rm -f "$(verify_n8n_key_file)" "$(verify_n8n_mcp_token_file)"
		echo "launch: removed the stale n8n API key file $(verify_n8n_key_file): no n8n volume exists for $SFCT_STACK_SUFFIX, so stack.sh makes a new owner and key"
	fi
	# Recorded before the start, so a start that fails half way is still ours to stop.
	printf 'id=%s\nrepo=%s\nprofile=mock\ntracker=%s\ncodehost=%s\nports=%s\nstarted=%s\ndispatch=%s\nclaude=%s\n' "$SFCT_VERIFY_ID" "$SFCT_VERIFY_REPO_ROOT" \
		"$tracker" "$codehost" "$SFCT_VERIFY_PORT_BASE" "$(date +%s)" "$dispatch" "$claude" >"$SFCT_VERIFY_OWNED_FILE"
	echo "launch: stack.sh mock up (suffix $SFCT_STACK_SUFFIX, n8n on $SFCT_N8N_URL, tracker $tracker, code host $codehost$([ "$dispatch" = 1 ] && echo ", dispatch host with the $claude claude"))"
	SFCT_TRACKER_BACKEND="$tracker" SFCT_CODEHOST_BACKEND="$codehost" \
		"$SFCT_VERIFY_REPO_ROOT/scripts/stack.sh" mock up 2>&1 | "$SFCT_VERIFY_SKILL_DIR/scripts/secrets.sh" | tee "$SFCT_VERIFY_STACK_DIR/launch.log"
	[ "${PIPESTATUS[0]}" = 0 ] || die "stack.sh mock up failed, see $SFCT_VERIFY_STACK_DIR/launch.log"
	for _ in $(seq 1 60); do healthy && break; sleep 1; done
	healthy || die "n8n at $SFCT_N8N_URL does not answer /webhook/profile with tracker $tracker and code host $codehost"
fi

if [ "$web" = 1 ]; then
	if [ -f "$SFCT_VERIFY_WEB_PIDFILE" ] && kill -0 "$(cat "$SFCT_VERIFY_WEB_PIDFILE")" 2>/dev/null; then
		echo "launch: reusing the web app this skill already started on $SFCT_VERIFY_WEB_URL"
	else
		verify_port_busy "$SFCT_VERIFY_WEB_PORT" && die "port $SFCT_VERIFY_WEB_PORT (web) is in use by pid $(verify_port_owner "$SFCT_VERIFY_WEB_PORT"), which this skill did not start"
		[ -x "$SFCT_VERIFY_REPO_ROOT/web/node_modules/.bin/vp" ] || die "web/node_modules is missing: run 'cd web && npm ci'"
		# setsid gives the server its own process group, so cleanup.sh can stop the whole tree.
		(
			cd "$SFCT_VERIFY_REPO_ROOT/web"
			SFCT_N8N_PROXY="$SFCT_N8N_URL" setsid node_modules/.bin/vp dev --port "$SFCT_VERIFY_WEB_PORT" --strictPort \
				>"$SFCT_VERIFY_WEB_LOG" 2>&1 &
			echo $! >"$SFCT_VERIFY_WEB_PIDFILE"
		)
		echo "launch: started the web app, pid $(cat "$SFCT_VERIFY_WEB_PIDFILE"), log $SFCT_VERIFY_WEB_LOG"
	fi
	for _ in $(seq 1 60); do
		curl -fs -m 3 "$SFCT_VERIFY_WEB_URL/" 2>/dev/null | grep -q '<div id="root"' && break
		kill -0 "$(cat "$SFCT_VERIFY_WEB_PIDFILE")" 2>/dev/null || { tail -20 "$SFCT_VERIFY_WEB_LOG" >&2; die "the web app exited early"; }
		sleep 1
	done
	curl -fs -m 3 "$SFCT_VERIFY_WEB_URL/" | grep -q '<div id="root"' || die "the web app does not answer on $SFCT_VERIFY_WEB_URL"
	[ "$(curl -fs -m 10 "$SFCT_VERIFY_WEB_URL/webhook/profile" | jq -r .profile)" = "$SFCT_VERIFY_PROFILE" ] \
		|| die "the web app's /webhook proxy does not reach this copy's n8n"
fi
echo "launch: ready, n8n $SFCT_N8N_URL$([ "$web" = 1 ] && echo ", web $SFCT_VERIFY_WEB_URL")$([ "$dispatch" = 1 ] && echo ", dispatch host with the $claude claude")"
