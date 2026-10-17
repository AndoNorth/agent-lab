# Every variable of this repository is named AIATM_<NAME>. Source this file, do not run it.
#
# OLD_ENV_NAMES lists the names the repository used before that prefix. A name here is now read by nothing, so
# `reject_old_env_names` fails loudly when one is still set, rather than letting a stale .env change nothing.
# The new name is AIATM_ plus the old one, except AI_ATM_NETWORK, which is now AIATM_NETWORK.
#
# To migrate a stack's .env files (and the "env" block of .claude/settings.local.json), prefix each name listed by
# the error with AIATM_ (docs/dev-env-setup.md#env-names).
#
# AMBIENT_ENV_NAMES are old names that an ordinary shell may also set for another tool (the gh CLI reads GITHUB_TOKEN,
# GitHub Actions sets GITHUB_API_URL, an Ollama client reads OLLAMA_HOST). They are refused in an env file and
# ignored in the shell.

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
  GITHUB_TOKEN
  GIT_CLONE_URL
  GIT_USERNAME
  GITHUB_REPO
  GITHUB_API_URL
  GITLAB_TOKEN
  GITLAB_URL
  GITLAB_PROJECT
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
  DOMAIN_NAME
  SUBDOMAIN
  SSL_EMAIL
  POSTGRES_NON_ROOT_USER
  POSTGRES_NON_ROOT_PASSWORD
  OLLAMA
  OLLAMA_HOST
  OLLAMA_CONTEXT_LENGTH
  AI_ATM_NETWORK
  PROFILE
)

AMBIENT_ENV_NAMES=(
  GITHUB_TOKEN GITHUB_API_URL GITLAB_TOKEN OLLAMA_HOST OLLAMA_CONTEXT_LENGTH PROFILE DOMAIN_NAME SUBDOMAIN SSL_EMAIL
)

new_env_name() {
  if [ "$1" = AI_ATM_NETWORK ]; then echo AIATM_NETWORK; else echo "AIATM_$1"; fi
}

# reject_old_env_names <file>...: exits 1, naming each replacement, when an old name is set in the shell or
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
  [ -z "$hit" ] || {
    printf 'refusing: this repository now prefixes its own variables with AIATM_, and these old names are not read any more:\n%s' "$hit" >&2
    echo "Rename them (docs/dev-env-setup.md#env-names)." >&2
    exit 1
  }
}
