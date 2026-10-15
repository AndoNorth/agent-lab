# Shared helpers for scripts that talk to the n8n REST API. Source it, do not run it.
#
# Config (environment variable first, then the files below):
#   N8N_URL          default http://localhost
#   N8N_API_KEY      env, or the "env" block of .claude/settings.local.json
#   INTEGRATION_KEY  env, or stacks/n8n/.env (may be empty)

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
# Gitignored config lives in the main checkout, not in a git worktree.
MAIN_ROOT="$(git -C "$REPO_ROOT" worktree list --porcelain | awk 'NR==1{print $2}')"
N8N_URL="${N8N_URL:-http://localhost}"

command -v jq >/dev/null || { echo "jq is required"; exit 2; }

find_file() {
  local root
  for root in "$REPO_ROOT" "$MAIN_ROOT"; do
    [ -f "$root/$1" ] && { echo "$root/$1"; return; }
  done
}

n8n_load_config() {
  local f
  if [ -z "${N8N_API_KEY:-}" ]; then
    f="$(find_file .claude/settings.local.json)"
    [ -n "$f" ] && N8N_API_KEY="$(jq -r '.env.N8N_API_KEY // empty' "$f")"
  fi
  if [ -z "${INTEGRATION_KEY:-}" ]; then
    f="$(find_file stacks/n8n/.env)"
    [ -n "$f" ] && INTEGRATION_KEY="$(grep '^INTEGRATION_KEY=' "$f" | cut -d= -f2- || true)"
  fi
  : "${N8N_API_KEY:?N8N_API_KEY not found. Set it in the environment or in .claude/settings.local.json}"
  INTEGRATION_KEY="${INTEGRATION_KEY:-}"
}

api() { curl -s -H "X-N8N-API-KEY: $N8N_API_KEY" -H "Content-Type: application/json" "$@"; }

# The mock LLM admin endpoint (published by the ticket-agent stack). Scripts that run through the LLM
# steps use the fixed-reply mode so they never depend on a model, and restore the mode when they end.
MOCK_ADMIN_DIRECT_URL="${MOCK_ADMIN_DIRECT_URL:-http://localhost:8000/_admin}"

set_llm_mode() {
  curl -s -X POST "$MOCK_ADMIN_DIRECT_URL/llm-mode" -H 'Content-Type: application/json' -d "{\"mode\":\"$1\"}" >/dev/null
}

# Sets the fixed mode and remembers the previous one in LLM_MODE_BEFORE, for restore_llm_mode.
llm_mode_fixed() {
  LLM_MODE_BEFORE="$(curl -s "$MOCK_ADMIN_DIRECT_URL/llm-mode" | jq -r '.mode // empty')"
  [ -n "$LLM_MODE_BEFORE" ] || { echo "the mock LLM admin endpoint did not answer at $MOCK_ADMIN_DIRECT_URL" >&2; exit 2; }
  set_llm_mode fixed
}

restore_llm_mode() { [ -z "${LLM_MODE_BEFORE:-}" ] || set_llm_mode "$LLM_MODE_BEFORE"; }
