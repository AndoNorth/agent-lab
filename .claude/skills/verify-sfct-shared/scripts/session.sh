#!/usr/bin/env bash
# Runs this checkout's isolated copy of the factory, with the web app, as a foreground session for a person who watches
# it in a browser. launch.sh exits and leaves the setsid web server and the containers running, so a launcher that stops
# its start command when a page goes idle cannot stop them; this script stays in the foreground and stops the web server
# itself, through the pidfile cleanup.sh uses, when it is told to stop.
#
# Usage: session.sh [--dispatch [--real-claude]] [--backends local] [--seed] [--down]
#   --dispatch, --real-claude, --backends local   passed to launch.sh, which reuses a copy this skill already started
#   --seed   run scripts/seed-runs.sh once the copy answers, so the run list and the metrics have data. It raises the
#            run-start cap of a copy this script starts to 50 an hour, which twelve runs need; a copy that is already
#            up keeps its cap, so the seed fails there until a --down session has removed it
#   --down   on stop also run cleanup.sh --volumes. Without it the containers and volumes stay, so the next start takes
#            seconds and keeps the runs
# Prints the web URL once it answers, then waits. It exits 0 on TERM, INT or HUP after stopping the web server, and
# exits 1, naming it, when the web server or a container that ran at the start stops.
set -uo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
S="$(dirname "${BASH_SOURCE[0]}")"

launch_args=() seed=0 down=0
while [ $# -gt 0 ]; do
	case "$1" in
		--dispatch | --real-claude) launch_args+=("$1") ;;
		--backends) [ "${2:-}" = local ] || { echo "session: --backends takes 'local'" >&2; exit 2; }; launch_args+=(--backends local); shift ;;
		--seed) seed=1 ;;
		--down) down=1 ;;
		*) echo "session: unknown flag $1" >&2; exit 2 ;;
	esac
	shift
done

stop_session() {
	local code="$1"
	trap '' TERM INT HUP
	if [ "$down" = 1 ]; then
		"$S/cleanup.sh" --volumes
	else
		"$S/cleanup.sh" --keep-stack
	fi
	exit "$code"
}
# Set before launch.sh starts, so a stop during a slow start still removes the web server that start made.
trap 'echo "session: told to stop"; stop_session 0' TERM INT HUP

[ "$seed" = 0 ] || export SFCT_RATE_CAP_PER_HOUR="${SFCT_RATE_CAP_PER_HOUR:-50}"
"$S/launch.sh" --web "${launch_args[@]}" || { echo "session: launch.sh failed, nothing to watch" >&2; stop_session 1; }
if [ "$seed" = 1 ]; then
	"$SFCT_VERIFY_REPO_ROOT/scripts/seed-runs.sh" || { echo "session: seed-runs.sh failed" >&2; stop_session 1; }
fi

running_containers() {
	local project
	for project in $(verify_projects); do
		docker ps --filter "label=com.docker.compose.project=$project" --format '{{.Names}}'
	done | sort
}
# The containers that run now are the ones whose stopping ends the session; one-shot init containers are already gone.
watched="$(running_containers)"
[ -n "$watched" ] || { echo "session: no container of the copy is running" >&2; stop_session 1; }

echo "session: web $SFCT_VERIFY_WEB_URL"
echo "session: running, stop with TERM, INT or HUP$([ "$down" = 1 ] && echo ', which also removes the copy and its volumes')"

while :; do
	sleep 2 &
	wait $!
	pid="$(cat "$SFCT_VERIFY_WEB_PIDFILE" 2>/dev/null || true)"
	if [ -z "$pid" ] || ! kill -0 "$pid" 2>/dev/null; then
		echo "session: the web server stopped (log $SFCT_VERIFY_WEB_LOG)" >&2
		stop_session 1
	fi
	gone="$(comm -23 <(echo "$watched") <(running_containers) | tr '\n' ' ')"
	if [ -n "$gone" ]; then
		echo "session: container stopped: $gone" >&2
		stop_session 1
	fi
done
