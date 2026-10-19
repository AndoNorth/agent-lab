#!/usr/bin/env bash
# The tracker and code host operation contract (scripts/check-ports.sh) against the backends of the isolated stack, or
# against a tracker and a code host the caller names. The check only speaks the neutral operations, so the same command
# is the bar for every backend: github and gitlab (mock fakes here), file, local, and the JIRA slice when it lands.
# Usage: verify.sh [--ticket ID] [--branch NAME] [--tracker-url URL --codehost-url URL]
#   with no URL, the URLs follow the backends the stack of this checkout runs (github: through n8n, file and local: local-backend,
#   jira: jira-tracker, which also runs jira-checks.sh: the opt-in label, no write, and the mock JIRA unchanged)
#   --branch   an existing branch on the code host, for the pull request checks (the local code host gets a fresh one made for it)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts/env.sh"

ticket="" branch="" tracker_url="" codehost_url="" codehost_url_given=""
while [ $# -gt 0 ]; do
	case "$1" in
		--ticket) ticket="$2"; shift 2 ;;
		--branch) branch="$2"; shift 2 ;;
		--tracker-url) tracker_url="$2"; shift 2 ;;
		--codehost-url) codehost_url="$2"; shift 2 ;;
		--backends | --tracker | --codehost) shift 2 ;; # launch flags, read by prepare.sh
		*) echo "verify: unknown flag $1" >&2; exit 2 ;;
	esac
done

args=()
if [ -n "$tracker_url$codehost_url" ]; then
	[ -n "$tracker_url" ] && [ -n "$codehost_url" ] || { echo "verify: --tracker-url and --codehost-url go together" >&2; exit 2; }
	codehost_url_given=1
	[ -n "$ticket" ] || { echo "verify: a tracker of your own needs --ticket, the id of a ticket that exists there" >&2; exit 2; }
else
	backends="$(verify_stack_backends)"
	[ -n "$backends" ] || { echo "verify: no stack started by this skill, run launch.sh (or run.sh ports, which does)" >&2; exit 1; }
	tracker="${backends%/*}" codehost="${backends#*/}"
	local_url="http://localhost:$AIATM_LOCAL_BACKEND_PORT"
	case "$tracker" in
		file) tracker_url="$local_url" ;;
		jira) tracker_url="http://localhost:$AIATM_JIRA_TRACKER_PORT" ;;
		*) tracker_url="$AIATM_N8N_URL/webhook/int" ;;
	esac
	if [ "$codehost" = local ]; then codehost_url="$local_url"; else codehost_url="$AIATM_N8N_URL/webhook/int"; fi
	if [ "$tracker" = github ] && { [ "$codehost" = github ] || [ "$codehost" = gitlab ]; }; then
		# Failure injection exists on the mock service only, and it turns on the rate-limit mapping and the pull request checks.
		args+=(--mock-admin "$AIATM_MOCK_ADMIN_DIRECT_URL")
		[ -n "$ticket" ] || ticket=1
	else
		[ -n "$ticket" ] || ticket=HOOK-102
	fi
	if [ "$codehost" = local ] && [ -z "$branch" ]; then
		# The MR record of an earlier check stays behind, so each check takes a branch of its own.
		branch="check-ports-$(date +%s)"
		docker exec -u 10001 "ticket-agent${AIATM_STACK_SUFFIX}-local-backend-1" git -c safe.directory='*' -C /local-git/repo.git branch "$branch" main
		echo "verify: made branch $branch in the local code host"
	fi
fi
[ -z "$branch" ] || args+=(--branch "$branch")
for u in "$tracker_url" "$codehost_url"; do
	# Any HTTP answer will do here (the contract checks judge it); a refused connection is named instead of surfacing as a bare curl exit code.
	curl -s -o /dev/null -m 10 "$u" || { echo "verify: nothing answers at $u (curl exit $?): start that backend, or check the URL" >&2; exit 1; }
done
echo "verify: tracker $tracker_url, code host $codehost_url, ticket $ticket"
if [ "${tracker:-}" != jira ]; then
	"$AIATM_VERIFY_REPO_ROOT/scripts/check-ports.sh" "$tracker_url" "$codehost_url" --ticket "$ticket" "${args[@]}"
	# What the GitLab code host does beyond the neutral contract: ci from the pipeline, notes in place, the tree and raw endpoints, its errors.
	if [ -z "${codehost_url_given:-}" ] && [ "${codehost:-}" = gitlab ]; then
		echo "== check-gitlab.sh"
		"$AIATM_VERIFY_REPO_ROOT/scripts/check-gitlab.sh"
	fi
	exit
fi
# The JIRA tracker: the neutral check, then the rules of JIRA, with the mock JIRA compared before and after.
before="$(mktemp)"
trap 'rm -f "$before"' EXIT
"$(dirname "${BASH_SOURCE[0]}")/jira-checks.sh" snapshot "$before"
rc=0
"$AIATM_VERIFY_REPO_ROOT/scripts/check-ports.sh" "$tracker_url" "$codehost_url" --ticket "$ticket" "${args[@]}" || rc=$?
"$(dirname "${BASH_SOURCE[0]}")/jira-checks.sh" check "$tracker_url" "$before" || rc=$?
exit "$rc"
