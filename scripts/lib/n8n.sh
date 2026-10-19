# Shared helpers for scripts that talk to the n8n REST API. Source it, do not run it.
#
# Config (environment variable first, then the files below):
#   AIATM_N8N_URL          default http://localhost
#   N8N_API_KEY      env, or stacks/.n8n-api-key<AIATM_STACK_SUFFIX> of an isolated copy, or the "env" block of .claude/settings.local.json
#   AIATM_INTEGRATION_KEY  env, or stacks/n8n/.env (may be empty)
#   AIATM_GIT_TOKEN        env, or either stack's .env. The value is never printed.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$REPO_ROOT/scripts/lib/env-names.sh"
# Gitignored config lives in the main checkout, not in a git worktree.
MAIN_ROOT="$(git -C "$REPO_ROOT" worktree list --porcelain | awk 'NR==1{print $2}')"
AIATM_N8N_URL="${AIATM_N8N_URL:-http://localhost}"

command -v jq >/dev/null || { echo "jq is required"; exit 2; }

find_file() {
  local root override
  # stack.sh takes the env files from these two variables, so the scripts that read the same files must too.
  case "$1" in
    stacks/n8n/.env) override="${AIATM_N8N_ENV_FILE:-}" ;;
    stacks/ticket-agent/.env) override="${AIATM_AGENT_ENV_FILE:-}" ;;
    *) override="" ;;
  esac
  if [ -n "$override" ]; then
    [ -f "$override" ] && echo "$override"
    return 0
  fi
  for root in "$REPO_ROOT" "$MAIN_ROOT"; do
    [ -f "$root/$1" ] && { echo "$root/$1"; return; }
  done
}

# Prints the value of NAME from the first of the stacks' .env files that sets it, or nothing.
env_file_value() {
  local f line value
  for f in "$(find_file stacks/n8n/.env)" "$(find_file stacks/ticket-agent/.env)"; do
    [ -n "$f" ] || continue
    line="$(grep "^$1=" "$f" | tail -n1 || true)"
    value="${line#*=}"
    # compose accepts a quoted value, so a quoted one has to read the same here
    value="${value#\"}"; value="${value%\"}"; value="${value#\'}"; value="${value%\'}"
    [ -n "$line" ] && [ -n "$value" ] && { printf '%s' "$value"; return 0; }
  done
  return 0
}

n8n_load_config() {
  local f
  reject_old_env_names "$(find_file stacks/n8n/.env)" "$(find_file stacks/ticket-agent/.env)" "$(find_file .claude/settings.local.json)"
  # An isolated copy of the stacks (AIATM_STACK_SUFFIX) has its own n8n, whose key stack.sh keeps in a file.
  if [ -z "${N8N_API_KEY:-}" ] && [ -n "${AIATM_STACK_SUFFIX:-}" ] && [ -s "$REPO_ROOT/stacks/.n8n-api-key$AIATM_STACK_SUFFIX" ]; then
    N8N_API_KEY="$(cat "$REPO_ROOT/stacks/.n8n-api-key$AIATM_STACK_SUFFIX")"
  fi
  if [ -z "${N8N_API_KEY:-}" ]; then
    f="$(find_file .claude/settings.local.json)"
    [ -n "$f" ] && N8N_API_KEY="$(jq -r '.env.N8N_API_KEY // empty' "$f")"
  fi
  if [ -z "${AIATM_INTEGRATION_KEY:-}" ]; then
    f="$(find_file stacks/n8n/.env)"
    [ -n "$f" ] && AIATM_INTEGRATION_KEY="$(grep '^AIATM_INTEGRATION_KEY=' "$f" | cut -d= -f2- || true)"
  fi
  : "${N8N_API_KEY:?N8N_API_KEY not found. Set it in the environment or in .claude/settings.local.json}"
  AIATM_INTEGRATION_KEY="${AIATM_INTEGRATION_KEY:-}"
  [ -n "${AIATM_GIT_TOKEN:-}" ] || AIATM_GIT_TOKEN="$(env_file_value AIATM_GIT_TOKEN)"
  AIATM_GIT_TOKEN="${AIATM_GIT_TOKEN:-}"
}

api() { curl -s -H "X-N8N-API-KEY: $N8N_API_KEY" -H "Content-Type: application/json" "$@"; }

# The mock service admin endpoint (published by the ticket-agent stack's mock profile). Scripts that run
# through the LLM steps use the fixed-reply mode so they never depend on a model, and restore the mode
# when they end. The live profile has no mock service, so these helpers only apply to the mock profile.
AIATM_MOCK_ADMIN_DIRECT_URL="${AIATM_MOCK_ADMIN_DIRECT_URL:-http://localhost:8000/_admin}"

set_llm_mode() {
  curl -s -X POST "$AIATM_MOCK_ADMIN_DIRECT_URL/llm-mode" -H 'Content-Type: application/json' -d "{\"mode\":\"$1\"}" >/dev/null
}

# Sets the fixed mode and remembers the previous one in LLM_MODE_BEFORE, for restore_llm_mode.
llm_mode_fixed() {
  LLM_MODE_BEFORE="$(curl -s "$AIATM_MOCK_ADMIN_DIRECT_URL/llm-mode" | jq -r '.mode // empty')"
  [ -n "$LLM_MODE_BEFORE" ] || { echo "the mock admin endpoint did not answer at $AIATM_MOCK_ADMIN_DIRECT_URL" >&2; exit 2; }
  set_llm_mode fixed
}

restore_llm_mode() { [ -z "${LLM_MODE_BEFORE:-}" ] || set_llm_mode "$LLM_MODE_BEFORE"; }

# Cancels every run that has not ended (a FAILED run waits for a restart, so it is open) and waits until none is left, so a script leaves nothing holding a ticket
# (and stack.sh is not refused a backend switch because a run is still open). Needs the worker running, which is
# why it keeps sending the cancel until the list is empty. Warns, and returns 1, when runs are still open.
cancel_open_runs() {
  local open id _
  for _ in $(seq 1 60); do
    open="$(curl -s -m 20 "$AIATM_N8N_URL/webhook/runs" | jq -r '.[]? | select(.state | IN("COMPLETED","CANCELLED") | not) | .run_id' 2>/dev/null || true)"
    [ -n "$open" ] || return 0
    for id in $open; do
      curl -s -m 20 -X POST "$AIATM_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null || true
    done
    sleep 1
  done
  echo "runs are still open after cancelling: $open" >&2
  return 1
}
