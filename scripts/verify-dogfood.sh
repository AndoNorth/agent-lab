#!/usr/bin/env bash
# verify-dogfood.sh
#
# After a dogfood pass: reads the issue's pull request straight from GitHub and checks what the pass promises, changing
# nothing. The pull request is open and on an agent/* branch, its title passes this repo's title rule
# (python/title_check.py), and the Actions runs of its head commit all succeeded, once they are done. It never merges or
# closes anything: the pull request is left for a person.
# Usage: ./scripts/verify-dogfood.sh [--wait-ci SECONDS] <issue-number>
#   --wait-ci   wait up to this long for the pull request's Actions runs to finish (default 0: read them once)
# Environment: SFCT_GITHUB_REPO, SFCT_GIT_TOKEN and GITHUB_API_URL, as reset-sandbox.sh. Exit 1 when a check failed.
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WAIT=0 N=""
while [ $# -gt 0 ]; do
  case "$1" in
    --wait-ci) WAIT="${2:?--wait-ci needs seconds}"; shift 2 ;;
    [0-9]*) N="$1"; shift ;;
    *) sed -n '2,/^set -uo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
[[ "$N" =~ ^[0-9]{1,10}$ ]] && [[ "$WAIT" =~ ^[0-9]{1,5}$ ]] || { echo "usage: $0 [--wait-ci SECONDS] <issue-number>" >&2; exit 2; }
source "$ROOT/scripts/lib/sandbox.sh"

failed=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; failed=1; }

view="$("$ROOT/scripts/verify-sandbox.sh" --json "$N")" || { echo "could not read #$N from GitHub" >&2; exit 1; }
prs="$(jq -c '[.prs[] | select(.head | startswith("agent/"))]' <<<"$view")"
[ "$(jq length <<<"$prs")" = 1 ] && ok "one pull request from an agent/ branch belongs to #$N" || { bad "$(jq length <<<"$prs") pull requests from an agent/ branch belong to #$N, wanted one"; exit 1; }
pr="$(jq -c '.[0]' <<<"$prs")"
echo "pull request #$(jq -r .number <<<"$pr"): $(jq -r .url <<<"$pr")"
echo "title: $(jq -r .title <<<"$pr")"
[ "$(jq -r .state <<<"$pr")" = open ] && ok "the pull request is open, left for a person to merge or close" || bad "the pull request is $(jq -r .state <<<"$pr"), wanted open"
title_out="$(python3 "$ROOT/python/title_check.py" title "$(jq -r .title <<<"$pr")" 2>&1)" && ok "the title passes python/title_check.py" || { bad "the title fails python/title_check.py"; echo "$title_out" | sed 's/^/        /'; }
[ "$(jq -r '.issue.status' <<<"$view")" = in-review ] || [ "$(jq -r '.issue.status' <<<"$view")" = done ] && ok "the issue is labelled $(jq -r .issue.status <<<"$view")" || bad "the issue is labelled $(jq -r .issue.status <<<"$view")"

sha="$(jq -r .head_sha <<<"$pr")"
deadline=$((SECONDS + WAIT))
while :; do
  gh GET "/actions/runs?head_sha=$sha&per_page=100"
  [ "$STATUS" = 200 ] || { bad "could not read the Actions runs of $sha (HTTP $STATUS)"; break; }
  # The newest run of each workflow counts: a run superseded by an edit of the title is not the pull request's state.
  runs="$(jq -c '[.workflow_runs | group_by(.name)[] | max_by(.run_number) | {name, status, conclusion}]' <<<"$BODY")"
  pending="$(jq '[.[] | select(.status != "completed")] | length' <<<"$runs")"
  [ "$(jq length <<<"$runs")" -gt 0 ] && [ "$pending" = 0 ] && break
  [ "$SECONDS" -lt "$deadline" ] || break
  sleep 15
done
if [ "$(jq length <<<"${runs:-[]}")" = 0 ]; then bad "no Actions run was found for head commit ${sha:0:8}"
else
  jq -r '.[] | "      \(.name): \(.status) \(.conclusion // "")"' <<<"$runs"
  [ "$pending" = 0 ] && ok "CI ran: every workflow's newest run on ${sha:0:8} is complete" || bad "CI is still running ($pending of $(jq length <<<"$runs") workflow runs)"
  [ "$(jq '[.[] | select(.status == "completed" and .conclusion != "success" and .conclusion != "skipped")] | length' <<<"$runs")" = 0 ] && ok "no workflow run failed" || bad "a workflow run failed"
fi
[ "$failed" = 0 ] && echo "verify-dogfood: ok" || echo "verify-dogfood: a check failed"
exit "$failed"
