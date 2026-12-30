#!/usr/bin/env bash
# Starts the web app's dev server for this copy of the stacks, on its own port and proxied to the copy's n8n, and waits until
# it answers. launch.sh --web calls it for the mock profile, and the sandbox skill's verify.sh --stand-in for the live one,
# where a person pastes their Claude token on its Start page. cleanup.sh stops it. It never touches a server it did not start.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
die() { echo "web: $*" >&2; exit 1; }

if [ -f "$SFCT_VERIFY_WEB_PIDFILE" ] && kill -0 "$(cat "$SFCT_VERIFY_WEB_PIDFILE")" 2>/dev/null; then
	echo "web: reusing the web app this skill already started on $SFCT_VERIFY_WEB_URL"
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
	echo "web: started the web app, pid $(cat "$SFCT_VERIFY_WEB_PIDFILE"), log $SFCT_VERIFY_WEB_LOG"
fi
for _ in $(seq 1 60); do
	curl -fs -m 3 "$SFCT_VERIFY_WEB_URL/" 2>/dev/null | grep -q '<div id="root"' && break
	kill -0 "$(cat "$SFCT_VERIFY_WEB_PIDFILE")" 2>/dev/null || { tail -20 "$SFCT_VERIFY_WEB_LOG" >&2; die "the web app exited early"; }
	sleep 1
done
curl -fs -m 3 "$SFCT_VERIFY_WEB_URL/" | grep -q '<div id="root"' || die "the web app does not answer on $SFCT_VERIFY_WEB_URL"
[ "$(curl -fs -m 10 "$SFCT_VERIFY_WEB_URL/webhook/profile" | jq -r .profile)" = "$SFCT_VERIFY_PROFILE" ] \
	|| die "the web app's /webhook proxy does not reach this copy's n8n"
