#!/usr/bin/env bash
# reset-sandbox.sh
#
# Puts the sandbox repo back to the state seed-sandbox.sh made, so every live test starts clean:
#   1. each ticket is open, carries agent:ready and no other agent:* label, and has the labels it was seeded with. A ticket is an issue whose title is one
#      of seeds/tickets.json, or that carries an agent:* label (the earlier seeds, HOOK-102 and the like, stay in the repo)
#   2. the comments the agent posted on those tickets are deleted. The agent's comments are the ones with its hidden
#      marker, `<!-- ticket-agent run=... kind=... -->`, so a comment of a person is never touched
#   3. the open pull requests from an agent/* branch are closed, and every agent/* branch is deleted
# It never edits a title or a body, and never touches main, other issues, other labels or other branches (it only
# warns when main has moved past the seed). It is idempotent: a second run finds nothing to do.
# Every write goes to the one repo named by AIATM_GITHUB_REPO and nowhere else.
#
# Usage:
#   ./scripts/reset-sandbox.sh [--dry-run] [--repo owner/name]
#
#   --dry-run   print what would change and change nothing
#   --repo      refuses to run unless it is the repo AIATM_GITHUB_REPO names, so a pasted command cannot reach another one
#
# Environment: AIATM_GITHUB_REPO (default AndoNorth/ai-atm-sandbox), AIATM_GITHUB_TOKEN or AIATM_GIT_TOKEN, both also read from the
# stacks' gitignored .env files and never printed, and AIATM_GITHUB_API_URL (default https://api.github.com).
# Permissions the token needs: Issues, Pull requests and Contents (all read and write).

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/sandbox.sh"

DRY=false
WANT_REPO=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run | -n) DRY=true; shift ;;
    --repo) WANT_REPO="${2:?--repo needs owner/name}"; shift 2 ;;
    *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
[ -z "$WANT_REPO" ] || [ "$WANT_REPO" = "$REPO" ] || { echo "refusing: --repo $WANT_REPO is not the repo AIATM_GITHUB_REPO names ($REPO)" >&2; exit 1; }

CHANGES=0
# change DESCRIPTION METHOD PATH [JSON]: one write, or its description under --dry-run
change() {
  local desc="$1"
  CHANGES=$((CHANGES + 1))
  if $DRY; then echo "  would $desc"; return; fi
  gh "${@:2}"
  case "$STATUS" in
    200 | 201 | 204) echo "  $desc" ;;
    403 | 404) refused "$desc" "Issues, Pull requests and Contents: read and write" ;;
    *) echo "unexpected answer to \"$desc\" (HTTP $STATUS)" >&2; exit 1 ;;
  esac
}

gh GET ""
case "$STATUS" in
  200) ;;
  404) echo "cannot see $REPO (HTTP 404): the repo does not exist, or the token cannot read it" >&2; exit 1 ;;
  401) echo "GitHub rejected the token (HTTP 401)" >&2; exit 1 ;;
  *) echo "unexpected answer reading $REPO (HTTP $STATUS)" >&2; exit 1 ;;
esac
echo "reset-sandbox: $REPO$($DRY && echo ' (dry run, nothing is written)')"

# ---------------------------------------------------------------------------- 1 and 2. the tickets
# title -> the labels seed-sandbox.sh gave that ticket, so a ticket that lost its project, type or sim labels gets them back
SEED_LABELS="$(jq -c 'map({key: "\(.key): \(.summary)", value: (["project:\(.project)", "type:\(.type)", "priority:\(.priority)", "sim:\(.sim)"] + .labels)}) | from_entries' "$REPO_ROOT/seeds/tickets.json")"
TITLES="$(jq -c 'keys' <<<"$SEED_LABELS")"
ISSUES="$(gh_all "/issues?state=all")" || exit 1
while read -r issue; do
  n="$(jq -r .number <<<"$issue")"
  echo "#$n $(jq -r .title <<<"$issue")"
  [ "$(jq -r .state <<<"$issue")" = open ] || change "reopen #$n" PATCH "/issues/$n" '{"state":"open"}'
  want="$(jq -c --argjson seed "$SEED_LABELS" '[.labels[].name | select(startswith("agent:") | not)] + ($seed[.title] // []) + ["agent:ready"] | unique' <<<"$issue")"
  if [ "$(jq -c '[.labels[].name] | sort' <<<"$issue")" != "$(jq -c 'sort' <<<"$want")" ]; then
    change "set the labels of #$n to $(jq -r 'join(", ")' <<<"$want") (was $(jq -r '[.labels[].name | select(startswith("agent:"))] | join(", ")' <<<"$issue"))" \
      PUT "/issues/$n/labels" "$(jq -c '{labels: .}' <<<"$want")"
  fi
  COMMENTS="$(gh_all "/issues/$n/comments")" || exit 1
  while read -r comment; do
    id="$(jq -r .id <<<"$comment")"
    change "delete the agent's comment $id on #$n ($(jq -r '.body | capture("kind=(?<k>[^ ]+)").k' <<<"$comment"))" DELETE "/issues/comments/$id"
  done < <(jq -c --arg re "$AGENT_MARKER_RE" '.[] | select(.body | test($re))' <<<"$COMMENTS")
done < <(jq -c --argjson titles "$TITLES" '.[] | select((.pull_request | not) and ((.title as $t | $titles | index($t)) or any(.labels[]; .name | startswith("agent:"))))' <<<"$ISSUES")

# ---------------------------------------------------------------------------- 3. pull requests and branches
# The pull requests go first: deleting the branch of an open one would close it with no word of why.
PRS="$(gh_all "/pulls?state=open")" || exit 1
while read -r pr; do
  n="$(jq -r .number <<<"$pr")"
  change "close pull request #$n ($(jq -r .head.ref <<<"$pr"))" PATCH "/pulls/$n" '{"state":"closed"}'
done < <(jq -c --arg repo "$REPO" '.[] | select((.head.ref | startswith("agent/")) and .head.repo.full_name == $repo)' <<<"$PRS")

gh GET "/git/matching-refs/heads/agent/"
[ "$STATUS" = 200 ] || { echo "could not list the agent/ branches (HTTP $STATUS)" >&2; exit 1; }
while read -r ref; do
  [[ "$ref" =~ ^refs/heads/agent/[A-Za-z0-9._/-]+$ ]] || { echo "  skipping the branch $ref, its name is not one the agent makes"; continue; }
  change "delete the branch ${ref#refs/heads/}" DELETE "/git/refs/${ref#refs/}"
done < <(jq -r '.[].ref' <<<"$BODY")

gh GET "/commits?per_page=2"
if [ "$STATUS" = 200 ] && [ "$(jq length <<<"$BODY")" -gt 1 ]; then
  echo "note: main has more than the seed commit (a pull request was merged?). This script leaves main alone."
fi

if [ "$CHANGES" -eq 0 ]; then echo "already clean, nothing to do"
elif $DRY; then echo "dry run: $CHANGES change(s) would be made"
else echo "done: $CHANGES change(s)"; fi
