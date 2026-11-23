#!/usr/bin/env bash
# The ticket-to-MR system end to end on the isolated mock stack, through n8n and the whole worker path:
#   1. scripts/check-ticket-agent.sh on the mock tracker and code host: a run through both gates with a rejection and a
#      change request, clarifying questions, a flaky merge request step, the trace, cancel, and a run that fails
#      then scripts/check-targets.sh: the targets route, what a run start refuses, and a targeted run to the MR gate
#   2. scripts/check-local-backends.sh on the file tracker and the local code host: a ticket added to the file by hand,
#      and a run through both gates that ends with the status in the file and an MR record holding the commit
#   3. scripts/check-jira-tracker.sh on the JIRA tracker (a fake acli over the mock JIRA) and the GitHub code host: only
#      labelled tickets are listed, a run completes with its tracker writes recorded as skipped, the run view and the
#      Tracker and MR check say read-only, and the mock JIRA is byte for byte the same afterwards
#   With --codehost gitlab (also given to run.sh) the first check is the mixed run, a GitHub tracker and the GitLab code host,
#   and the second and third checks are skipped
# Usage: verify.sh [--skip-local] [--skip-jira] [--codehost gitlab]
#   --skip-local   skip the second check, which switches the backends (the switch recreates the stack's Temporal volume)
#   --skip-jira    skip the third check, which switches them again
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts/env.sh"

skip_local=0 skip_jira=0
while [ $# -gt 0 ]; do
	case "$1" in
		--skip-local) skip_local=1; shift ;;
		--skip-jira) skip_jira=1; shift ;;
		--codehost) [ "${2:-}" != gitlab ] || { skip_local=1; skip_jira=1; }; shift 2 ;; # launch's, read by prepare.sh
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
echo "== check-targets.sh (mock $backends, the mock run targets)"
AIATM_TRACKER_BACKEND="${backends%/*}" AIATM_CODEHOST_BACKEND="${backends#*/}" "$AIATM_VERIFY_REPO_ROOT/scripts/check-targets.sh"

if [ "$skip_local" = 0 ]; then
	echo "== launch.sh --backends local"
	"$AIATM_VERIFY_SKILL_DIR/scripts/launch.sh" --backends local
	echo "== check-local-backends.sh (file tracker and local code host)"
	"$AIATM_VERIFY_REPO_ROOT/scripts/check-local-backends.sh"
fi
if [ "$skip_jira" = 0 ]; then
	echo "== launch.sh --tracker jira --codehost github"
	"$AIATM_VERIFY_SKILL_DIR/scripts/launch.sh" --tracker jira --codehost github
	echo "== check-jira-tracker.sh (JIRA tracker through a fake acli, GitHub code host)"
	"$AIATM_VERIFY_REPO_ROOT/scripts/check-jira-tracker.sh"
fi
echo "verify: the workflow checks passed"
