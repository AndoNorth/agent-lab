#!/usr/bin/env bash
# verify-sandbox.sh
#
# Prints one sandbox ticket the way GitHub holds it, read straight from the GitHub API and independent of the app:
# its state and labels, the comments the agent posted (the ones with its hidden marker), and the pull requests
# associated with it (from an agent/* branch, titled with the ticket's title or linking the issue) with branch, commits
# and files changed, and whether the issue's own timeline shows the pull request. That is what the run page claims,
# so the two can be read side by side, and `gh-axi issue view <n>` and `gh-axi pr view <n>` show the same facts.
# It only reads.
#
# Usage:
#   ./scripts/verify-sandbox.sh [--json] <issue-number>
#
#   --json   print one JSON object (repo, issue, comments, prs) instead of the text. check-live.sh and live-pass.sh use it.
#
# Environment: AIATM_GITHUB_REPO, AIATM_GITHUB_TOKEN or AIATM_GIT_TOKEN and AIATM_GITHUB_API_URL, as reset-sandbox.sh.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/sandbox.sh"

JSON=false
N=""
while [ $# -gt 0 ]; do
  case "$1" in
    --json) JSON=true; shift ;;
    [0-9]*) N="$1"; shift ;;
    *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
[[ "$N" =~ ^[0-9]{1,10}$ ]] || { echo "usage: $0 [--json] <issue-number>" >&2; exit 2; }

gh GET "/issues/$N"
case "$STATUS" in
  200) ;;
  404) echo "no issue #$N in $REPO (HTTP 404), or the token cannot read it" >&2; exit 1 ;;
  *) echo "unexpected answer reading #$N in $REPO (HTTP $STATUS)" >&2; exit 1 ;;
esac
ISSUE="$BODY"
[ "$(jq 'has("pull_request")' <<<"$ISSUE")" = false ] || { echo "#$N is a pull request, not a ticket" >&2; exit 1; }
URL="$(jq -r .html_url <<<"$ISSUE")"

COMMENTS="$(gh_all "/issues/$N/comments")" || exit 1
AGENT_COMMENTS="$(jq -c --arg re "$AGENT_MARKER_RE" '[.[] | select(.body | test($re)) | {id, created_at, updated_at, run: (.body | capture("run=(?<r>[^ ]+)").r), kind: (.body | capture("kind=(?<k>[^ ]+)").k), body: (.body | gsub("\n*<!-- ticket-agent [^>]*-->"; ""))}]' <<<"$COMMENTS")"

# The timeline is long (every label change is an event), so every page is read.
TIMELINE="$(gh_all "/issues/$N/timeline")" || exit 1
LINKED="$(jq -c '[.[] | select(.event == "cross-referenced" and (.source.issue.pull_request != null)) | .source.issue.number]' <<<"$TIMELINE")"

PULLS="$(gh_all "/pulls?state=all")" || exit 1
PRS='[]'
while read -r pr; do
  pn="$(jq -r .number <<<"$pr")"
  gh GET "/pulls/$pn"
  [ "$STATUS" = 200 ] || { echo "could not read /pulls/$pn (HTTP $STATUS)" >&2; exit 1; }
  detail="$BODY"
  files="$(gh_all "/pulls/$pn/files")" || exit 1
  pcomments="$(gh_all "/issues/$pn/comments")" || exit 1
  PRS="$(jq -c --argjson d "$detail" --argjson f "$files" --argjson l "$LINKED" --argjson c "$(jq -c --arg re "$AGENT_MARKER_RE" '[.[] | select(.body | test($re)) | .id]' <<<"$pcomments")" \
    '. + [{number: $d.number, url: $d.html_url, state: (if $d.merged then "merged" else $d.state end), draft: $d.draft, title: $d.title,
           head: $d.head.ref, head_sha: $d.head.sha, base: $d.base.ref, commits: $d.commits,
           additions: $d.additions, deletions: $d.deletions, timeline_linked: ($l | index($d.number) != null), agent_comments: ($c | length),
           files: [$f[] | {filename, status, additions, deletions}]}]' <<<"$PRS")"
done < <(jq -c --arg title "$(jq -r .title <<<"$ISSUE")" --arg url "$URL" \
  '.[] | select((.head.ref | startswith("agent/")) and ((.title | contains($title)) or ((.body // "") | contains($url + ")"))))' <<<"$PULLS")

OUT="$(jq -n --arg repo "$REPO" --argjson i "$ISSUE" --argjson c "$AGENT_COMMENTS" --argjson p "$PRS" \
  '{repo: $repo,
    issue: {number: $i.number, key: ($i.title | split(":")[0]), title: $i.title, url: $i.html_url, state: $i.state,
            labels: ([$i.labels[].name] | sort),
            status: ([$i.labels[].name | select(startswith("agent:")) | ltrimstr("agent:")] | if length == 1 then .[0] elif length == 0 then "none" else "conflict: " + join(",") end)},
    comments: $c, prs: $p}')"

if $JSON; then jq . <<<"$OUT"; exit 0; fi
jq -r '
  "\(.repo) #\(.issue.number)",
  "  title:    \(.issue.title)",
  "  url:      \(.issue.url)",
  "  state:    \(.issue.state)",
  "  status:   \(.issue.status)",
  "  labels:   \(.issue.labels | join(", "))",
  "agent comments (\(.comments | length))",
  (.comments[] | "  \(.id)  kind=\(.kind)  run=\(.run)  created \(.created_at)  updated \(.updated_at)", "    " + (.body | gsub("\n"; "\n    "))),
  "pull requests (\(.prs | length))",
  (.prs[] | "  #\(.number)  \(.state)\(if .draft then " (draft)" else "" end)  \(.head) -> \(.base)  \(.commits) commit(s)  head \(.head_sha[0:8])",
            "    url:   \(.url)",
            "    title: \(.title)",
            "    shown in the issue timeline: \(if .timeline_linked then "yes" else "no" end)   agent comments on the PR: \(.agent_comments)",
            "    files changed (\(.files | length), +\(.additions) -\(.deletions))",
            (.files[] | "      \(.status)  \(.filename)  +\(.additions) -\(.deletions)"))' <<<"$OUT"
