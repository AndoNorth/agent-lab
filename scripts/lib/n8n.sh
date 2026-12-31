# Shared helpers for scripts that talk to the n8n REST API. Source it, do not run it.
#
# Config (environment variable first, then the files below):
#   SFCT_N8N_URL          default http://localhost
#   N8N_API_KEY      env, or stacks/.n8n-api-key<SFCT_STACK_SUFFIX> of an isolated copy, or the "env" block of .claude/settings.local.json
#   SFCT_INTEGRATION_KEY  env, or stacks/n8n/.env (may be empty)
#   SFCT_GIT_TOKEN        env, or either stack's .env. The value is never printed.

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
source "$REPO_ROOT/scripts/lib/env-names.sh"
# Gitignored config lives in the main checkout, not in a git worktree.
MAIN_ROOT="$(git -C "$REPO_ROOT" worktree list --porcelain | awk 'NR==1{print $2}')"
SFCT_N8N_URL="${SFCT_N8N_URL:-http://localhost}"

command -v jq >/dev/null || { echo "jq is required"; exit 2; }

find_file() {
  local root override
  # stack.sh takes the env files from these two variables, so the scripts that read the same files must too.
  case "$1" in
    stacks/n8n/.env) override="${SFCT_N8N_ENV_FILE:-}" ;;
    stacks/ticket-agent/.env) override="${SFCT_AGENT_ENV_FILE:-}" ;;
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
  # An isolated copy of the stacks (SFCT_STACK_SUFFIX) has its own n8n, whose key stack.sh keeps in a file.
  if [ -z "${N8N_API_KEY:-}" ] && [ -n "${SFCT_STACK_SUFFIX:-}" ] && [ -s "$REPO_ROOT/stacks/.n8n-api-key$SFCT_STACK_SUFFIX" ]; then
    N8N_API_KEY="$(cat "$REPO_ROOT/stacks/.n8n-api-key$SFCT_STACK_SUFFIX")"
  fi
  if [ -z "${N8N_API_KEY:-}" ]; then
    f="$(find_file .claude/settings.local.json)"
    [ -n "$f" ] && N8N_API_KEY="$(jq -r '.env.N8N_API_KEY // empty' "$f")"
  fi
  if [ -z "${SFCT_INTEGRATION_KEY:-}" ]; then
    f="$(find_file stacks/n8n/.env)"
    [ -n "$f" ] && SFCT_INTEGRATION_KEY="$(grep '^SFCT_INTEGRATION_KEY=' "$f" | cut -d= -f2- || true)"
  fi
  : "${N8N_API_KEY:?N8N_API_KEY not found. Set it in the environment or in .claude/settings.local.json}"
  SFCT_INTEGRATION_KEY="${SFCT_INTEGRATION_KEY:-}"
  [ -n "${SFCT_GIT_TOKEN:-}" ] || SFCT_GIT_TOKEN="$(env_file_value SFCT_GIT_TOKEN)"
  SFCT_GIT_TOKEN="${SFCT_GIT_TOKEN:-}"
}

api() { curl -s -H "X-N8N-API-KEY: $N8N_API_KEY" -H "Content-Type: application/json" "$@"; }

# The mock service admin endpoint (published by the ticket-agent stack's mock profile). Scripts that run
# through the LLM steps use the fixed-reply mode so they never depend on a model, and restore the mode
# when they end. The live profile has no mock service, so these helpers only apply to the mock profile.
SFCT_MOCK_ADMIN_DIRECT_URL="${SFCT_MOCK_ADMIN_DIRECT_URL:-http://localhost:8000/_admin}"

set_llm_mode() {
  curl -s -X POST "$SFCT_MOCK_ADMIN_DIRECT_URL/llm-mode" -H 'Content-Type: application/json' -d "{\"mode\":\"$1\"}" >/dev/null
}

# Sets the fixed mode and remembers the previous one in LLM_MODE_BEFORE, for restore_llm_mode.
llm_mode_fixed() {
  LLM_MODE_BEFORE="$(curl -s "$SFCT_MOCK_ADMIN_DIRECT_URL/llm-mode" | jq -r '.mode // empty')"
  [ -n "$LLM_MODE_BEFORE" ] || { echo "the mock admin endpoint did not answer at $SFCT_MOCK_ADMIN_DIRECT_URL" >&2; exit 2; }
  set_llm_mode fixed
}

restore_llm_mode() { [ -z "${LLM_MODE_BEFORE:-}" ] || set_llm_mode "$LLM_MODE_BEFORE"; }

# Cancels every run that has not ended (a FAILED run waits for a restart, so it is open) and waits until none is left, so a script leaves nothing holding a ticket
# (and stack.sh is not refused a backend switch because a run is still open). Needs the worker running, which is
# why it keeps sending the cancel until the list is empty. Warns, and returns 1, when runs are still open.
cancel_open_runs() {
  local open id _
  for _ in $(seq 1 60); do
    open="$(curl -s -m 20 "$SFCT_N8N_URL/webhook/runs" | jq -r '.[]? | select(.state | IN("COMPLETED","CANCELLED") | not) | .run_id' 2>/dev/null || true)"
    [ -n "$open" ] || return 0
    for id in $open; do
      curl -s -m 20 -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null || true
    done
    sleep 1
  done
  echo "runs are still open after cancelling: $open" >&2
  return 1
}

# Cancels one run and waits until it has ended, for a script that must leave open no run it started but must not touch
# runs it did not start, such as those on a person's own stack. Like cancel_open_runs it needs the worker, keeps sending
# the cancel, and warns and returns 1 when the run is still open.
# A run reads CANCELLED as soon as a cancel is taken, but it holds its ticket until it has written the ticket back to ready
# and ended, which the run list shows: it gives an open run its start time as updated_at and an ended one its end time.
# A run that started before the engine's cancel-ends-flow patch can lose a cancel taken just as a step finishes and go on
# to its next gate, so the cancel is sent again whenever the run reads neither CANCELLED nor COMPLETED.
cancel_run() {
  local id="$1" run state _
  for _ in $(seq 1 60); do
    run="$(curl -s -m 20 "$SFCT_N8N_URL/webhook/runs" | jq -c --arg id "$id" 'first(.[]? | select(.run_id == $id)) // {}' 2>/dev/null || echo '{}')"
    state="$(jq -r '.state // empty' <<<"$run")"
    # Not listed: started a moment ago, or ended so long ago that newer runs pushed it out, so its own view says which.
    [ -n "$state" ] || state="$(curl -s -m 20 "$SFCT_N8N_URL/webhook/run?id=$id" | jq -r '.state // empty' 2>/dev/null || true)"
    case "$state" in
      COMPLETED | CANCELLED) [ "$(jq -r 'has("started_at") and .updated_at == .started_at' <<<"$run")" = true ] || return 0 ;;
      *) curl -s -m 20 -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "{\"run_id\":\"$id\",\"action\":\"cancel\"}" >/dev/null || true ;;
    esac
    sleep 1
  done
  echo "run $id is still open after cancelling it: ${state:-unreadable}" >&2
  return 1
}
