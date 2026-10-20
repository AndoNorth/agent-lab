#!/usr/bin/env bash
# Brings the isolated mock stack up with the web app's dev server, proxied to it, and runs the doctor on it.
# Arguments go to launch.sh, so `run.sh web both -- --tracker jira` runs the read-only tracker journey instead.
# --codehost <backend> and --tracker <backend> are launch.sh's: `--codehost gitlab` is the mixed stack (GitHub tracker,
# GitLab code host), where the journey also checks the merge request row of the Tracker and MR strip.
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts"
launch=()
while [ $# -gt 0 ]; do
	case "$1" in
		--tracker | --codehost) launch+=("$1" "$2"); shift 2 ;;
		*) echo "prepare: unknown flag $1" >&2; exit 2 ;;
	esac
done
"$S/launch.sh" --web "${launch[@]}"
"$S/doctor.sh" --web
