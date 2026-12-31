#!/usr/bin/env bash
# create-agent-labels.sh
#
# Creates the six agent:* status labels the factory reads and sets on a repo's issues (the colours seed-sandbox.sh gives them
# on the sandbox). A label that exists is left as it is, whatever its colour or description, so a second run changes nothing.
# It writes only labels, to the one repo SFCT_GITHUB_REPO names (default AndoNorth/ai-atm-sandbox).
#
# Usage:
#   ./scripts/create-agent-labels.sh [--dry-run]
#
#   --dry-run   print the labels that are missing and create nothing
#
# Environment: SFCT_GITHUB_REPO, SFCT_GIT_TOKEN (never printed) and GITHUB_API_URL, as reset-sandbox.sh.
# Permissions the token needs: Issues, read and write.

set -euo pipefail
DRY=false
case "${1:-}" in
  "") ;;
  --dry-run | -n) DRY=true ;;
  *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
source "$(dirname "${BASH_SOURCE[0]}")/lib/sandbox.sh"

LABELS=("agent:ready:0e8a16" "agent:running:1d76db" "agent:needs-input:fbca04" "agent:in-review:5319e7" "agent:done:6f42c1" "agent:failed:d73a4a")
CREATED=0 KEPT=0

gh GET ""
case "$STATUS" in
  200) ;;
  404) echo "cannot see $REPO (HTTP 404): the repo does not exist, or the token cannot read it" >&2; exit 1 ;;
  401) echo "GitHub rejected the token (HTTP 401)" >&2; exit 1 ;;
  *) echo "unexpected answer reading $REPO (HTTP $STATUS)" >&2; exit 1 ;;
esac
existing="$(gh_all /labels | jq -r '.[].name')"

for entry in "${LABELS[@]}"; do
  name="${entry%:*}" color="${entry##*:}"
  # GitHub compares label names without regard to case, so a label that differs only in case counts as present.
  if grep -qixF "$name" <<<"$existing"; then KEPT=$((KEPT + 1)); continue; fi
  if $DRY; then echo "  would create label $name"; CREATED=$((CREATED + 1)); continue; fi
  gh POST "/labels" "$(jq -nc --arg n "$name" --arg c "$color" '{name: $n, color: $c}')"
  case "$STATUS" in
    201) CREATED=$((CREATED + 1)); echo "  created label $name" ;;
    422) KEPT=$((KEPT + 1)) ;; # made meanwhile
    403 | 404) refused "creating label $name" "Issues: read and write" ;;
    *) echo "unexpected answer creating label $name (HTTP $STATUS)" >&2; exit 1 ;;
  esac
done
$DRY && verb="would create" || verb="created"
echo "$REPO: $verb $CREATED label(s), $KEPT already there"
