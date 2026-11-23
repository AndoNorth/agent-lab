#!/usr/bin/env bash
# Brings the isolated mock stack up with the mock tracker and code host, which check-ticket-agent.sh needs. verify.sh
# switches to the file tracker and the local code host for the second check, and the next prepare switches back.
# --codehost gitlab brings it up with the GitLab code host instead (the mixed run: GitHub tracker, GitLab code host).
set -euo pipefail
S="$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts"
launch=()
while [ $# -gt 0 ]; do
	case "$1" in
		--codehost) launch+=("$1" "$2"); shift 2 ;;
		--skip-local | --skip-jira) shift ;; # verify.sh's
		*) echo "prepare: unknown flag $1" >&2; exit 2 ;;
	esac
done
"$S/launch.sh" "${launch[@]}"
"$S/doctor.sh"
