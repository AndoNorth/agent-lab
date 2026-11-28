# A variable this repository introduced is named SFCT_<NAME>. A variable a tool or platform defines keeps that
# tool's name and is never owned here. Source this file, do not run it.
#
# OLD_ENV_NAMES lists the names the repository used before that prefix. A name here is now read by nothing, so
# `reject_old_env_names` fails loudly when one is still set, rather than letting a stale .env change nothing.
# The new name is SFCT_ plus the old one, except AI_ATM_NETWORK, which is now SFCT_NETWORK.
#
# To migrate a stack's .env files (and the "env" block of .claude/settings.local.json), prefix each name listed by
# the error with SFCT_ (docs/guides/dev-env-setup.md#env-names).
#
# AMBIENT_ENV_NAMES are old names that an ordinary shell may also set for another tool (an Ollama client reads
# OLLAMA_HOST). They are refused in an env file and ignored in the shell.
#
# STALE_ENV_NAMES are "stale:replacement" pairs. The first prefixing pass also prefixed names that a tool defines
# (SFCT_GITHUB_API_URL, SFCT_DOMAIN_NAME, ...), and the token had two names. They are refused in the shell and in
# an env file. GITHUB_TOKEN and GITLAB_TOKEN are the tool variables that SFCT_GIT_TOKEN fills (export_git_tool_token),
# so they are refused in an env file, and ignored in the shell where the gh CLI may set them.

OLD_ENV_NAMES=(
  TRACKER_BACKEND
  CODEHOST_BACKEND
  TRACKER_FILE_NAME
  TRACKER_FILE
  TRACKER_BASE_URL
  CODEHOST_BASE_URL
  HARNESS_TIMEOUT_S
  HARNESS_UID
  HARNESS_GID
  HARNESS
  MODEL_PLAN
  MODEL_IMPLEMENT
  INTEGRATION_KEY
  GATEWAY_DB_PATH
  GATEWAY_PORT
  GATEWAY_URL
  GATEWAY_DIRECT_URL
  INFERENCE_URL
  INFERENCE_TPM_LIMIT
  INFERENCE_MAX_CONCURRENT
  INFERENCE_QUEUE_WAIT_S
  INFERENCE_UPSTREAM_TIMEOUT_S
  GIT_TOKEN
  GIT_CLONE_URL
  GIT_USERNAME
  GITHUB_REPO
  JIRA_API_TOKEN
  JIRA_EMAIL
  JIRA_BASE_URL
  JIRA_PROJECT
  JIRA_STATUS_MAP
  RATE_CAP_PER_HOUR
  MIN_LLM_TOKENS
  LLM_URL
  LLM_PLAN_TIMEOUT_S
  TASK_QUEUE
  RUNNER_URL
  RUNNER_MAX_JOBS
  RUNNER_GIT_MOUNT
  RUNNER_GIT_TOKEN
  POLLER_GRACE_S
  JOB_RETENTION_S
  JOBS_DIR
  CANNED_PATCH_DIR
  CLAUDE_BIN
  WRAPPER_URL
  WRAPPER_PORT
  WRAPPER_DIRECT_URL
  LOCAL_BACKEND_PORT
  LOCAL_GIT_DIR
  LOCAL_UID
  LOCAL_GID
  TICKETS_DIR
  MOCK_LLM_URL
  MOCK_LLM_MODE
  MOCK_DB_PATH
  MOCK_JIRA_URL
  MOCK_ADMIN_URL
  MOCK_ADMIN_DIRECT_URL
  MOCK_APIS_PORT
  SEEDS_DIR
  SANDBOX_DIR
  OLLAMA_HOST_PORT
  OLLAMA_RELAY_BIND
  OLLAMA_RELAY
  OLLAMA_PRIVATE_PORT
  ANTHROPIC_API_URL
  STACK_SUFFIX
  N8N_DEFAULT_NETWORK
  N8N_HOST_PORT
  N8N_PUBLIC_URL
  N8N_ENV_FILE
  AGENT_ENV_FILE
  N8N_URL
  N8N_BASE_URL
  N8N_PROXY
  TEMPORAL_PORT
  TEMPORAL_UI_PORT
  TEMPORAL_UI_URL
  TRAEFIK_PORT
  TRAEFIK_DASHBOARD_PORT
  TRAEFIK_ENABLE
  OLLAMA
  OLLAMA_HOST
  OLLAMA_CONTEXT_LENGTH
  AI_ATM_NETWORK
  PROFILE
)

AMBIENT_ENV_NAMES=(
  OLLAMA_HOST OLLAMA_CONTEXT_LENGTH PROFILE
)

STALE_ENV_NAMES=(
  SFCT_GITHUB_TOKEN:SFCT_GIT_TOKEN
  GITHUB_TOKEN:SFCT_GIT_TOKEN
  GITLAB_TOKEN:SFCT_GIT_TOKEN
  SFCT_GITHUB_API_URL:GITHUB_API_URL
  SFCT_GITLAB_URL:GITLAB_URL
  SFCT_GITLAB_PROJECT:GITLAB_PROJECT
  SFCT_GITLAB_TOKEN:SFCT_GIT_TOKEN
  SFCT_DOMAIN_NAME:DOMAIN_NAME
  SFCT_SUBDOMAIN:SUBDOMAIN
  SFCT_SSL_EMAIL:SSL_EMAIL
  SFCT_POSTGRES_NON_ROOT_USER:POSTGRES_NON_ROOT_USER
  SFCT_POSTGRES_NON_ROOT_PASSWORD:POSTGRES_NON_ROOT_PASSWORD
)

# The one token a person sets is SFCT_GIT_TOKEN. The code host backend decides which tool variable it fills: GITHUB_TOKEN
# for github, which the deploy script writes into n8n's "GitHub Token" credential (the tracker uses it too when it is
# github), and GITLAB_TOKEN for gitlab, which it writes into "GitLab Token". No other file sets a tool token variable.
export_git_tool_token() {
  if [ "${SFCT_CODEHOST_BACKEND:-github}" = github ] || [ "${SFCT_TRACKER_BACKEND:-github}" = github ]; then
    export GITHUB_TOKEN="${SFCT_GIT_TOKEN:-}"
  fi
  if [ "${SFCT_CODEHOST_BACKEND:-github}" = gitlab ]; then export GITLAB_TOKEN="${SFCT_GIT_TOKEN:-}"; fi
}

new_env_name() {
  if [ "$1" = AI_ATM_NETWORK ]; then echo SFCT_NETWORK; else echo "SFCT_$1"; fi
}

# reject_old_env_names <file>...: exits 1, naming each replacement, when an old or stale name is set in the shell or
# defined in one of the files (a missing file is skipped). A file is a NAME=value env file, or a settings JSON
# whose "env" block holds the names (.claude/settings.local.json).
reject_old_env_names() {
  local name file ambient hit="" skip
  for name in "${OLD_ENV_NAMES[@]}"; do
    skip=false
    for ambient in "${AMBIENT_ENV_NAMES[@]}"; do [ "$ambient" != "$name" ] || skip=true; done
    if ! $skip && [ -n "${!name+x}" ]; then hit+="  $name is set in the shell: use $(new_env_name "$name")"$'\n'; fi
    for file in "$@"; do
      [ -f "$file" ] || continue
      if case "$file" in
        *.json) jq -e --arg n "$name" '(.env // {}) | has($n)' "$file" >/dev/null 2>&1 ;;
        *) grep -qE "^(export +)?$name=" "$file" ;;
      esac; then hit+="  $name in $file: use $(new_env_name "$name")"$'\n'; fi
    done
  done
  local pair stale
  for pair in "${STALE_ENV_NAMES[@]}"; do
    stale="${pair%%:*}"
    case "$stale" in GITHUB_TOKEN | GITLAB_TOKEN) ;; *) [ -z "${!stale+x}" ] || hit+="  $stale is set in the shell: use ${pair#*:}"$'\n' ;; esac
    for file in "$@"; do
      [ -f "$file" ] || continue
      if case "$file" in
        *.json) jq -e --arg n "$stale" '(.env // {}) | has($n)' "$file" >/dev/null 2>&1 ;;
        *) grep -qE "^(export +)?$stale=" "$file" ;;
      esac; then hit+="  $stale in $file: use ${pair#*:}"$'\n'; fi
    done
  done
  # The working-title prefix this project used before SFCT_. Nothing reads these any more.
  local prev names
  while IFS= read -r prev; do
    [ -z "$prev" ] || hit+="  $prev is set in the shell: use SFCT_${prev#AIATM_}"$'\n'
  done < <(compgen -e | grep '^AIATM_' || true)
  for file in "$@"; do
    [ -f "$file" ] || continue
    case "$file" in
      *.json) names="$(jq -r '(.env // {}) | keys[] | select(startswith("AIATM_"))' "$file" 2>/dev/null || true)" ;;
      *) names="$(grep -oE '^(export +)?AIATM_[A-Z0-9_]+=' "$file" | sed -E 's/^(export +)?//; s/=$//' || true)" ;;
    esac
    for prev in $names; do hit+="  $prev in $file: use SFCT_${prev#AIATM_}"$'\n'; done
  done
  [ -z "$hit" ] || {
    printf 'refusing: this repository prefixes only the variables it introduced with SFCT_, and these names are not read any more:\n%s' "$hit" >&2
    echo "Rename them (docs/guides/dev-env-setup.md#env-names)." >&2
    exit 1
  }
}
