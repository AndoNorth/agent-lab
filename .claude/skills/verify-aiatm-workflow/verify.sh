#!/usr/bin/env bash
# The ticket-to-MR system end to end on the isolated mock stack, through n8n and the whole worker path:
#   1. scripts/check-ticket-agent.sh on the mock tracker and code host: a run through both gates with a rejection and a
#      change request, clarifying questions, a flaky merge request step, the trace, cancel, and a run that fails
#   2. scripts/check-local-backends.sh on the file tracker and the local code host: a ticket added to the file by hand,
#      and a run through both gates that ends with the status in the file and an MR record holding the commit
#   With --codehost gitlab (also given to run.sh) the first check is the mixed run, a GitHub tracker and the GitLab code host,
#   and the second check is skipped
# Usage: verify.sh [--skip-local] [--codehost gitlab]
#   --skip-local   only the first check, which needs no backend switch (the switch recreates the stack's Temporal volume)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts/env.sh"

skip_local=0
while [ $# -gt 0 ]; do
	case "$1" in
		--skip-local) skip_local=1; shift ;;
		--codehost) [ "${2:-}" != gitlab ] || skip_local=1; shift 2 ;; # launch's, read by prepare.sh
		*) echo "verify: unknown flag $1" >&2; exit 2 ;;
	esac
done

backends="$(verify_stack_backends)"
case "$backends" in
	github/github | github/gitlab) ;;
	*) echo "verify: the stack is not on the mock tracker and a mock code host (github or gitlab), run launch.sh" >&2; exit 1 ;;
esac
echo "== check-ticket-agent.sh (mock $backends)"
AIATM_TRACKER_BACKEND="${backends%/*}" AIATM_CODEHOST_BACKEND="${backends#*/}" "$AIATM_VERIFY_REPO_ROOT/scripts/check-ticket-agent.sh"

if [ "$skip_local" = 0 ]; then
	echo "== launch.sh --backends local"
	"$AIATM_VERIFY_SKILL_DIR/scripts/launch.sh" --backends local
	echo "== check-local-backends.sh (file tracker and local code host)"
	"$AIATM_VERIFY_REPO_ROOT/scripts/check-local-backends.sh"
fi
echo "verify: the workflow checks passed"
