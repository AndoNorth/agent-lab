#!/usr/bin/env bash
# Brings the isolated mock stack up for the tracker and code host under test, unless the caller names a tracker and a
# code host that are already running (--tracker-url and --codehost-url). The launch flags are the ones launch.sh takes.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts"
launch=()
external=0
while [ $# -gt 0 ]; do
	case "$1" in
		--backends) launch+=("$1" "$2"); shift 2 ;;
		--tracker | --codehost) launch+=("$1" "$2"); shift 2 ;;
		--tracker-url | --codehost-url) external=1; shift 2 ;;
		--ticket | --branch) shift 2 ;;
		*) echo "prepare: unknown flag $1" >&2; exit 2 ;;
	esac
done
if [ "$external" = 1 ]; then
	echo "prepare: checking a tracker and code host that are already running, so no stack is started"
	exit 0
fi
"$S/launch.sh" "${launch[@]}"
"$S/doctor.sh"
