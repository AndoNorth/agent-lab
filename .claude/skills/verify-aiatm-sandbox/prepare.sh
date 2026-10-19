#!/usr/bin/env bash
# Live: runs this skill's doctor, then records that this skill owns the isolated live stack it is about to start, so the
# shared cleanup can stop it. Nothing is started here: scripts/live-pass.sh brings the live stacks up itself.
# --rehearse: brings the isolated mock stack up instead, for the scripts' wiring against the mock service.
# Takes the flags of verify.sh, and uses the ones the doctor knows.
set -euo pipefail
here="$(dirname "${BASH_SOURCE[0]}")"
doctor=() rehearse=0
while [ $# -gt 0 ]; do
	case "$1" in
		--rehearse) rehearse=1; doctor+=("$1") ;;
		--allow-reset) doctor+=("$1") ;;
		--answer | --keep-stack | --cancel) ;;
		--ticket) shift ;;
		*) echo "prepare: unknown flag $1" >&2; exit 2 ;;
	esac
	shift
done

if [ "$rehearse" = 1 ]; then
	"$here/../verify-aiatm-shared/scripts/launch.sh"
	exec "$here/doctor.sh" "${doctor[@]}"
fi

"$here/doctor.sh" "${doctor[@]+"${doctor[@]}"}"
export AIATM_VERIFY_PROFILE=live
source "$here/../verify-aiatm-shared/scripts/env.sh"
if ! verify_stack_is_ours; then
	mkdir -p "$AIATM_VERIFY_STACK_DIR"
	printf 'id=%s\nrepo=%s\nprofile=live\ntracker=github\ncodehost=github\nports=%s\nstarted=%s\n' "$AIATM_VERIFY_ID" "$AIATM_VERIFY_REPO_ROOT" \
		"$AIATM_VERIFY_PORT_BASE" "$(date +%s)" >"$AIATM_VERIFY_OWNED_FILE"
fi
