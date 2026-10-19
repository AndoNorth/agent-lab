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
# Every write goes to the one repo named by AIATM_GITHUB_REPO and nowhere else.
# With AIATM_CODEHOST_BACKEND=gitlab it seeds the GitLab sandbox project instead: the first commit and the protection
# of the default branch, and no issues or labels, because the tickets live in the tracker (scripts/lib/seed-gitlab.sh).
#
# Usage:
#   ./scripts/seed-sandbox.sh
#
# Environment:
#   AIATM_GITHUB_REPO      owner/name, default AndoNorth/ai-atm-sandbox
#   AIATM_GIT_TOKEN        the token. Also read from the stacks' gitignored .env files.
#                    The value is never printed.
#   GITHUB_API_URL   default https://api.github.com. Pointing it at the mock service
#                    (http://localhost:8000/github) runs the same labels and issues against the mock.
#   AIATM_CODEHOST_BACKEND github (default) or gitlab. With gitlab, GITLAB_PROJECT and GITLAB_URL name the project.
#   AIATM_GIT_CLONE_URL    where the first commit is pushed, default https://github.com/$AIATM_GITHUB_REPO.git.
#                    With a GITHUB_API_URL that is not GitHub the first commit is skipped unless this is set.
#
# Permissions the token needs on the repo: Issues (read and write) for the labels and issues, and
# Contents (read and write) for the first commit. A refused write names the permission that is missing.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
source "$(dirname "${BASH_SOURCE[0]}")/lib/first-commit.sh"

BACKEND="${AIATM_CODEHOST_BACKEND:-}"
[ -n "$BACKEND" ] || BACKEND="$(env_file_value AIATM_CODEHOST_BACKEND)"
case "${BACKEND:-github}" in
  github) ;;
  gitlab) source "$(dirname "${BASH_SOURCE[0]}")/lib/seed-gitlab.sh"; exit 0 ;;
  *) echo "AIATM_CODEHOST_BACKEND=$BACKEND has nothing to seed: use github or gitlab" >&2; exit 1 ;;
esac
source "$(dirname "${BASH_SOURCE[0]}")/lib/sandbox.sh"

SEEDS="$REPO_ROOT/seeds"
STATUS_LABELS=("agent:ready:0e8a16" "agent:running:1d76db" "agent:needs-input:fbca04" "agent:in-review:5319e7" "agent:done:6f42c1" "agent:failed:d73a4a")
CREATED=0
KEPT=0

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
CLONE_URL="${AIATM_GIT_CLONE_URL:-}"
[ -n "$CLONE_URL" ] || ! $host_is_github || CLONE_URL="https://github.com/$REPO.git"

gh GET "/commits?per_page=1"
if [ "$STATUS" = 409 ] && [ -n "$CLONE_URL" ]; then
  if seed_push_first_commit "$CLONE_URL" x-access-token; then
    echo "  created main from seeds/sandbox-package"
    CREATED=$((CREATED + 1))
  else
    echo "refused: the first commit could not be pushed. The token needs the 'Contents: read and write' permission on $REPO." >&2
    echo "$PUSH_ERROR" >&2
    exit 1
  fi
elif [ "$STATUS" = 409 ]; then
  echo "  the repo has no commits, and no AIATM_GIT_CLONE_URL is set for a non-GitHub host: skipping the first commit"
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
