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
		--stand-in) doctor+=("$1") ;;
		--run | --claude-token-file) shift ;;
		--answer | --keep-stack | --cancel) ;;
		--ticket) shift ;;
		*) echo "prepare: unknown flag $1" >&2; exit 2 ;;
	esac
	shift
done

if [ "$rehearse" = 1 ]; then
	"$here/../verify-sfct-shared/scripts/launch.sh"
	exec "$here/doctor.sh" "${doctor[@]}"
fi

"$here/doctor.sh" "${doctor[@]+"${doctor[@]}"}"
export SFCT_VERIFY_PROFILE=live
source "$here/../verify-sfct-shared/scripts/env.sh"
if ! verify_stack_is_ours; then
	mkdir -p "$SFCT_VERIFY_STACK_DIR"
	printf 'id=%s\nrepo=%s\nprofile=live\ntracker=github\ncodehost=github\nports=%s\nstarted=%s\n' "$SFCT_VERIFY_ID" "$SFCT_VERIFY_REPO_ROOT" \
		"$SFCT_VERIFY_PORT_BASE" "$(date +%s)" >"$SFCT_VERIFY_OWNED_FILE"
fi
