# Shared helpers for the scripts that read or write the sandbox repo. Source it, do not run it.
#
#   REPO             owner/name, from AIATM_GITHUB_REPO (environment, then a stack .env), default AndoNorth/ai-atm-sandbox.
#                    Every request is built under /repos/$REPO, so a script that sources this file cannot reach another repo.
#   API              AIATM_GITHUB_API_URL, default https://api.github.com
#   TOKEN            AIATM_GITHUB_TOKEN or AIATM_GIT_TOKEN, from the environment or a stack .env. Never printed, and given to curl
#                    on stdin, so it is not on a command line.
#   LIVE_KEYS        the seeded tickets of the live profile (shared by seed-sandbox.sh and reset-sandbox.sh)
#   gh METHOD PATH [JSON]   one request under the repo, sets STATUS and BODY
#   gh_all PATH             every page of a list, printed as one JSON array
#   refused WHAT PERMISSION a write the token may not make: names the permission and exits

source "$(dirname "${BASH_SOURCE[0]}")/n8n.sh"

REPO="${AIATM_GITHUB_REPO:-}"
[ -n "$REPO" ] || REPO="$(env_file_value AIATM_GITHUB_REPO)"
REPO="${REPO:-AndoNorth/ai-atm-sandbox}"
API="${AIATM_GITHUB_API_URL:-https://api.github.com}"
API="${API%/}"
TOKEN="${AIATM_GITHUB_TOKEN:-${AIATM_GIT_TOKEN:-}}"
[ -n "$TOKEN" ] || TOKEN="$(env_file_value AIATM_GITHUB_TOKEN)"
[ -n "$TOKEN" ] || TOKEN="$(env_file_value AIATM_GIT_TOKEN)"
[ -n "$TOKEN" ] || { echo "AIATM_GITHUB_TOKEN (or AIATM_GIT_TOKEN) is not set, in the environment or in a stack .env" >&2; exit 1; }
[[ "$REPO" =~ ^[A-Za-z0-9._-]+/[A-Za-z0-9._-]+$ ]] || { echo "AIATM_GITHUB_REPO must look like owner/name" >&2; exit 1; }
# The tickets gemma4:latest fixed with passing tests in the live runs ("Observed results (slice 5)"), and the vague one.
LIVE_KEYS='["BUG-401","BUG-403","BUG-404"]'
# The hidden marker every comment of the agent carries (python/ticket_agent/mr.py), which is how its comments are found.
AGENT_MARKER_RE='<!-- ticket-agent run=[^ ]+ kind=[^ ]+ -->'

STATUS=""
BODY=""
gh() {
  local method="$1" path="$2" data="${3:-}" out
  local args=(-s -m 30 --config - -w $'\n%{http_code}' -X "$method" "$API/repos/$REPO$path"
    -H 'Accept: application/vnd.github+json' -H 'X-GitHub-Api-Version: 2022-11-28' -H 'User-Agent: ai-atm-seed')
  [ -n "$data" ] && args+=(-H 'Content-Type: application/json' -d "$data")
  out="$(printf 'header = "Authorization: Bearer %s"\n' "$TOKEN" | curl "${args[@]}")"
  STATUS="${out##*$'\n'}"
  BODY="${out%$'\n'*}"
}

gh_all() {
  local path="$1" sep='?' page=1 all='[]'
  case "$path" in *\?*) sep='&' ;; esac
  while :; do
    gh GET "$path${sep}per_page=100&page=$page"
    [ "$STATUS" = 200 ] || { echo "could not list $path (HTTP $STATUS)" >&2; return 1; }
    [ "$(jq length <<<"$BODY")" -gt 0 ] || break
    all="$(jq -cs 'add' <<<"$all"$'\n'"$BODY")"
    page=$((page + 1))
  done
  printf '%s' "$all"
}

refused() {  # refused WHAT PERMISSION
  echo "refused: $1 (HTTP $STATUS). The token needs the '$2' permission on $REPO." >&2
  echo "  GitHub said: $(jq -r '.message // empty' <<<"$BODY" 2>/dev/null | head -c 200)" >&2
  exit 1
}
