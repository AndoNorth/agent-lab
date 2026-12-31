#!/usr/bin/env bash
# Brings the isolated mock stack up with the stand-in dispatch host and the web app's dev server, then runs the doctor.
# Switching a copy between this and the plain mock stack recreates the agent-runner, wrapper and worker (they all read
# SFCT_HARNESS) and creates or removes the dispatch host. --real-claude and --bash-sandbox give the stand-in the runner
# image's claude, and a launch without them puts the fake back; --run belongs to verify.sh, which run.sh hands the same
# arguments.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-sfct-shared/scripts"
flags=()
while [ $# -gt 0 ]; do
	case "$1" in
		--real-claude | --bash-sandbox) flags=(--real-claude) ;;
		--run) shift ;;
		*) echo "prepare: unknown argument $1 (the dispatch domain takes --real-claude [--run ID] or --bash-sandbox)" >&2; exit 2 ;;
	esac
	shift
done
"$S/launch.sh" --dispatch "${flags[@]}" --web
"$S/doctor.sh" --web
