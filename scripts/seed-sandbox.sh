#!/usr/bin/env bash
# seed-sandbox.sh
#
# Seeds the sandbox repo the live profile works on, so a fresh one is a single command away:
#   1. the default branch (main), as one commit of seeds/sandbox-package/, when the repo has no commits
#   2. the labels: the six agent:* status labels, and the project:, type:, priority: and sim: labels
#   3. the live issues from seeds/tickets.json (the two small bugs a local model fixed in the slice 5 runs, and the
#      vague one), all agent:ready
# It is idempotent: a label or an issue that exists is left alone, so a second run changes nothing, and
# it never edits an issue, because the agent relabels those as it works.
# Every write goes to the one repo named by GITHUB_REPO and nowhere else.
#
# Usage:
#   ./scripts/seed-sandbox.sh
#
# Environment:
#   GITHUB_REPO      owner/name, default AndoNorth/ai-atm-sandbox
#   GITHUB_TOKEN     the token, or GIT_TOKEN. Both are also read from the stacks' gitignored .env files.
#                    The value is never printed.
#   GITHUB_API_URL   default https://api.github.com. Pointing it at the mock service
#                    (http://localhost:8000/github) runs the same labels and issues against the mock.
#   GIT_CLONE_URL    where the first commit is pushed, default https://github.com/$GITHUB_REPO.git.
#                    With a GITHUB_API_URL that is not GitHub the first commit is skipped unless this is set.
#
# Permissions the token needs on the repo: Issues (read and write) for the labels and issues, and
# Contents (read and write) for the first commit. A refused write names the permission that is missing.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"

REPO="${GITHUB_REPO:-AndoNorth/ai-atm-sandbox}"
API="${GITHUB_API_URL:-https://api.github.com}"
API="${API%/}"
SEEDS="$REPO_ROOT/seeds"
TOKEN="${GITHUB_TOKEN:-${GIT_TOKEN:-}}"
[ -n "$TOKEN" ] || TOKEN="$(env_file_value GITHUB_TOKEN)"
[ -n "$TOKEN" ] || TOKEN="$(env_file_value GIT_TOKEN)"
[ -n "$TOKEN" ] || { echo "GITHUB_TOKEN (or GIT_TOKEN) is not set, in the environment or in a stack .env" >&2; exit 1; }
[[ "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || { echo "GITHUB_REPO must look like owner/name" >&2; exit 1; }
# The tickets gemma4:latest fixed with passing tests in the live runs ("Observed results (slice 5)"), and the vague one.
LIVE_KEYS='["BUG-401","BUG-403","BUG-404"]'
STATUS_LABELS=("agent:ready:0e8a16" "agent:running:1d76db" "agent:needs-input:fbca04" "agent:in-review:5319e7" "agent:done:6f42c1" "agent:failed:d73a4a")
CREATED=0
KEPT=0

STATUS=""
BODY=""
# gh METHOD PATH [JSON]. PATH is under the repo, which is the only place this script writes.
# The token goes to curl on stdin, so it is not on a command line.
gh() {
  local method="$1" path="$2" data="${3:-}" out
  local args=(-s -m 30 --config - -w $'\n%{http_code}' -X "$method" "$API/repos/$REPO$path"
    -H 'Accept: application/vnd.github+json' -H 'X-GitHub-Api-Version: 2022-11-28' -H 'User-Agent: ai-atm-seed')
  [ -n "$data" ] && args+=(-H 'Content-Type: application/json' -d "$data")
  out="$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

refused() {  # refused WHAT PERMISSION
  echo "refused: $1 (HTTP $STATUS). The token needs the '$2' permission on $REPO." >&2
  echo "  GitHub said: $(jq -r '.message // empty' <<<"$BODY" 2>/dev/null | head -c 200)" >&2
  exit 1
}

gh GET ""
case "$STATUS" in
  200) ;;
  404) echo "cannot see $REPO (HTTP 404): the repo does not exist, or the token cannot read it" >&2; exit 1 ;;
  401) echo "GitHub rejected the token (HTTP 401)" >&2; exit 1 ;;
  *) echo "unexpected answer reading $REPO (HTTP $STATUS)" >&2; exit 1 ;;
esac
[ "$(jq -r '.has_issues' <<<"$BODY")" = "true" ] || { echo "issues are disabled on $REPO" >&2; exit 1; }
echo "seeding $REPO"

# ---------------------------------------------------------------------------- 1. the first commit
host_is_github=false
[ "$API" = "https://api.github.com" ] && host_is_github=true
CLONE_URL="${GIT_CLONE_URL:-}"
[ -n "$CLONE_URL" ] || ! $host_is_github || CLONE_URL="https://github.com/$REPO.git"

gh GET "/commits?per_page=1"
if [ "$STATUS" = 409 ] && [ -n "$CLONE_URL" ]; then
  command -v git >/dev/null || { echo "git is required for the first commit" >&2; exit 1; }
  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  cp -R "$SEEDS/sandbox-package/." "$work/"
  git -C "$work" init -q -b main
  git -C "$work" add -A
  git -C "$work" -c user.name="ticket-agent seed" -c user.email="seed@example.invalid" commit -q -m "Initial commit: the acme sample package"
  # The token reaches git through a credential helper that reads the environment, so it is not in
  # the remote URL or in .git/config.
  if SEED_TOKEN="$TOKEN" GIT_TERMINAL_PROMPT=0 git -C "$work" \
      -c credential.helper= -c 'credential.helper=!f() { echo username=x-access-token; echo "password=$SEED_TOKEN"; }; f' \
      push -q "$CLONE_URL" main 2>"$work/push.log"; then
    echo "  created main from seeds/sandbox-package"
    CREATED=$((CREATED + 1))
  else
    echo "refused: the first commit could not be pushed. The token needs the 'Contents: read and write' permission on $REPO." >&2
    sed "s/$TOKEN/***/g" "$work/push.log" | head -5 >&2
    exit 1
  fi
elif [ "$STATUS" = 409 ]; then
  echo "  the repo has no commits, and no GIT_CLONE_URL is set for a non-GitHub host: skipping the first commit"
elif [ "$STATUS" = 200 ]; then
  echo "  main exists, leaving the code alone"
  KEPT=$((KEPT + 1))
else
  echo "  could not tell whether the repo has commits (HTTP $STATUS), skipping the first commit"
fi

# ---------------------------------------------------------------------------- 2. labels
existing_labels() {
  local page=1
  while :; do
    gh GET "/labels?per_page=100&page=$page"
    [ "$STATUS" = 200 ] || { echo "could not list labels (HTTP $STATUS)" >&2; exit 1; }
    [ "$(jq length <<<"$BODY")" -gt 0 ] || break
    jq -r '.[].name' <<<"$BODY"
    page=$((page + 1))
  done
}
LABELS="$(existing_labels)"

ensure_label() {  # ensure_label NAME COLOR
  if grep -qxF "$1" <<<"$LABELS"; then KEPT=$((KEPT + 1)); return; fi
  gh POST "/labels" "$(jq -nc --arg n "$1" --arg c "$2" '{name: $n, color: $c}')"
  case "$STATUS" in
    201) CREATED=$((CREATED + 1)); LABELS="$LABELS"$'\n'"$1"; echo "  created label $1" ;;
    422) KEPT=$((KEPT + 1)) ;;  # created meanwhile
    403 | 404) refused "creating label $1" "Issues: read and write" ;;
    *) echo "unexpected answer creating label $1 (HTTP $STATUS)" >&2; exit 1 ;;
  esac
}

for entry in "${STATUS_LABELS[@]}"; do
  ensure_label "${entry%:*}" "${entry##*:}"
done

TICKETS="$(jq -c --argjson keys "$LIVE_KEYS" '[.[] | select(.key as $k | $keys | index($k))]' "$SEEDS/tickets.json")"
labels_of() {  # the labels one ticket carries, same rule as the mock profile
  jq -c '["agent:ready", "project:\(.project)", "type:\(.type)", "priority:\(.priority)", "sim:\(.sim)"] + .labels' <<<"$1"
}
while read -r ticket; do
  while read -r name; do
    case "$name" in
      project:*) color="c5def5" ;; type:*) color="bfd4f2" ;; priority:*) color="fef2c0" ;; sim:*) color="ededed" ;; *) color="cfd3d7" ;;
    esac
    [ "$name" = "agent:ready" ] || ensure_label "$name" "$color"
  done < <(labels_of "$ticket" | jq -r '.[]')
done < <(jq -c '.[]' <<<"$TICKETS")

# ---------------------------------------------------------------------------- 3. issues
existing_titles() {
  local page=1
  while :; do
    gh GET "/issues?state=all&per_page=100&page=$page"
    [ "$STATUS" = 200 ] || { echo "could not list issues (HTTP $STATUS)" >&2; exit 1; }
    [ "$(jq length <<<"$BODY")" -gt 0 ] || break
    jq -r '.[] | select(.pull_request | not) | .title' <<<"$BODY"
    page=$((page + 1))
  done
}
TITLES="$(existing_titles)"

while read -r ticket; do
  title="$(jq -r '"\(.key): \(.summary)"' <<<"$ticket")"
  if grep -qxF "$title" <<<"$TITLES"; then KEPT=$((KEPT + 1)); continue; fi
  body="$(jq -r '.description + (if (.acceptance | length) > 0 then "\n\n## Acceptance criteria\n" + (.acceptance | map("- " + .) | join("\n")) else "" end)' <<<"$ticket")"
  payload="$(jq -nc --arg t "$title" --arg b "$body" --argjson l "$(labels_of "$ticket")" '{title: $t, body: $b, labels: $l}')"
  gh POST "/issues" "$payload"
  case "$STATUS" in
    201) CREATED=$((CREATED + 1)); echo "  created issue #$(jq -r .number <<<"$BODY"): $title"; sleep 1 ;;
    403 | 404 | 410) refused "creating issue \"$title\"" "Issues: read and write" ;;
    *) echo "unexpected answer creating issue \"$title\" (HTTP $STATUS)" >&2; exit 1 ;;
  esac
done < <(jq -c '.[]' <<<"$TICKETS")

echo "done: $CREATED created, $KEPT already there"
