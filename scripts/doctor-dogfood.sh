#!/usr/bin/env bash
# doctor-dogfood.sh
#
# Read-only: can a dogfood pass (scripts/live-pass.sh --dogfood) run on the repo SFCT_GITHUB_REPO names? It reads the repo
# through the one-repo token and changes nothing, and it prints names, never a value.
#   - the token reads the repo and may write to it, and may read its Actions runs (the factory reads CI from them)
#   - the six agent:* labels exist (scripts/create-agent-labels.sh makes them)
#   - the targets file names this repo and no other
#   - with --ticket N: the issue is open, an issue and not a pull request, labelled agent:ready and no other agent:* label,
#     and written by someone who may write to the repo, because its body becomes the prompt
#   - with --claude-token-file FILE: the file is mode 600 and has a CLAUDE_SUB_TOKEN= line
# Usage: ./scripts/doctor-dogfood.sh [--ticket N] [--targets-file FILE] [--claude-token-file FILE]
# Environment: SFCT_GITHUB_REPO (default AndoNorth/agent-lab), SFCT_GIT_TOKEN (default: the SFCT_GIT_TOKEN= line of
# ~/.config/agent-lab/dogfood.env, or SFCT_DOGFOOD_TOKEN_FILE) and GITHUB_API_URL. Exit 1 when a check failed.

set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TICKET="" TARGETS="" CLAUDE_FILE=""
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket) TICKET="${2:?--ticket needs an issue number}"; shift 2 ;;
    --targets-file) TARGETS="${2:?--targets-file needs a file}"; shift 2 ;;
    --claude-token-file) CLAUDE_FILE="${2:?--claude-token-file needs a file}"; shift 2 ;;
    *) sed -n '2,/^set -uo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
[ -z "$TICKET" ] || [[ "$TICKET" =~ ^[0-9]{1,10}$ ]] || { echo "--ticket takes an issue number" >&2; exit 2; }
source "$(dirname "${BASH_SOURCE[0]}")/lib/dogfood-env.sh"
# lib/sandbox.sh exits when the token or the repo name is unusable, which is this doctor's answer too.
source "$ROOT/scripts/lib/sandbox.sh"

failed=0
ok() { echo "ok    $*"; }
bad() { echo "FAIL  $*"; failed=1; }

gh GET ""
case "$STATUS" in
  200) ok "the token reads $REPO"
       [ "$(jq -r '.permissions.push // false' <<<"$BODY")" = true ] && ok "the token may write to $REPO" || bad "the token may not write to $REPO (Contents, Issues and Pull requests: read and write)"
       [ "$(jq -r .has_issues <<<"$BODY")" = true ] && ok "issues are enabled" || bad "issues are disabled on $REPO" ;;
  401) bad "GitHub rejected the token (HTTP 401)" ;;
  *) bad "the token cannot see $REPO (HTTP $STATUS): wrong repo, or a token for another one" ;;
esac

gh GET "/actions/runs?per_page=1"
[ "$STATUS" = 200 ] && ok "the token reads Actions runs, which is how the factory reads a pull request's CI" \
  || bad "the token cannot read Actions runs (HTTP $STATUS): give it Actions: read, or CI cannot be watched"

if labels="$(gh_all /labels 2>/dev/null | jq -r '.[].name')"; then
  missing=""
  for l in ready running needs-input in-review done failed; do grep -qixF "agent:$l" <<<"$labels" || missing="$missing agent:$l"; done
  [ -z "$missing" ] && ok "the six agent:* labels exist" || bad "labels missing:$missing (scripts/create-agent-labels.sh creates them)"
else bad "could not list the labels"; fi

targets="${TARGETS:-${SFCT_TARGETS_HOST_FILE:-$ROOT/workspaces/agent-lab/targets.yaml}}"
if [ -f "$targets" ]; then
  other="$(sed -n 's/^[^#]*[[:space:]]project: *\([A-Za-z0-9_.\/-]*\).*/\1/p' "$targets" | sort -u | grep -vixF "$REPO" || true)"
  [ -z "$other" ] && ok "$(basename "$targets") names $REPO and no other repo" || bad "$(basename "$targets") names $other, not $REPO"
else bad "no targets file at $targets"; fi

if [ -n "$CLAUDE_FILE" ]; then
  if [ ! -f "$CLAUDE_FILE" ]; then bad "no Claude token file at $CLAUDE_FILE"
  else
    [ "$(stat -c %a "$CLAUDE_FILE")" = 600 ] && ok "the Claude token file is mode 600" || bad "the Claude token file must be mode 600"
    grep -q '^CLAUDE_SUB_TOKEN=.' "$CLAUDE_FILE" && ok "the Claude token file has a CLAUDE_SUB_TOKEN= line" || bad "the Claude token file has no CLAUDE_SUB_TOKEN= line"
  fi
fi

if [ -n "$TICKET" ]; then
  gh GET "/issues/$TICKET"
  if [ "$STATUS" != 200 ]; then bad "cannot read issue #$TICKET (HTTP $STATUS)"
  else
    issue="$BODY"
    [ "$(jq 'has("pull_request")' <<<"$issue")" = false ] && ok "#$TICKET is an issue" || bad "#$TICKET is a pull request"
    [ "$(jq -r .state <<<"$issue")" = open ] && ok "#$TICKET is open" || bad "#$TICKET is not open"
    agent="$(jq -r '[.labels[].name | select(startswith("agent:"))] | join(",")' <<<"$issue")"
    [ "$agent" = "agent:ready" ] && ok "#$TICKET carries agent:ready and no other agent:* label" || bad "#$TICKET carries agent labels '$agent', wanted exactly agent:ready"
    author="$(jq -r .user.login <<<"$issue")"
    gh GET "/collaborators/$author/permission"
    if [ "$STATUS" = 200 ]; then
      case "$(jq -r .permission <<<"$BODY")" in admin | write | maintain) ok "the author of #$TICKET may write to $REPO" ;; *) bad "the author of #$TICKET cannot write to $REPO, so the factory refuses the issue" ;; esac
    else bad "could not read the author's permission (HTTP $STATUS)"; fi
    jq -r '.body // ""' <<<"$issue" | grep -qiE '^#{1,6} *acceptance criteria' && ok "#$TICKET has an Acceptance criteria list" || bad "#$TICKET has no Acceptance criteria heading"
  fi
fi

[ "$failed" = 0 ] && echo "doctor: a dogfood pass can run on $REPO" || echo "doctor: a dogfood pass cannot run yet, fix the FAIL lines first"
exit "$failed"
