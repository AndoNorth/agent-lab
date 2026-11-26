#!/usr/bin/env bash
# stack.sh
#
# Starts or stops the three stacks (Temporal, n8n, ticket-agent) in one profile, then deploys the n8n
# workflows for the selected backends.
#
#   live  - real GitHub (the repo in AIATM_GITHUB_REPO, or the GitLab project in GITLAB_PROJECT with
#           AIATM_CODEHOST_BACKEND=gitlab) and a real Ollama
#   mock  - GitHub- and GitLab-shaped fakes, a bare git remote and a canned LLM: no network, no GPU, no token
#
# Usage:
#   ./scripts/stack.sh <live|mock> <up|down|status> [--force]
#
# Environment (shell variables rank above the env files, so these choose the providers):
#   AIATM_TRACKER_BACKEND, AIATM_CODEHOST_BACKEND
#                                       which backend serves each port, default github. `gitlab` (the code host
#                                       only) opens the merge request on the GitLab project named by GITLAB_PROJECT
#                                       and GITLAB_URL (default https://gitlab.com), and the runner pushes to it
#                                       over HTTPS with AIATM_GIT_TOKEN. `file` (a json or
#                                       yaml ticket file) and `local` (a bare repo with an MR record per
#                                       branch) need no account: local-backend serves them, and the
#                                       file-tracker and local-git compose profiles are added for you
#                                       `jira` reads tickets from JIRA through acli, read-only: jira-tracker serves it, the
#                                       jira-tracker compose profile is added for you, and AIATM_JIRA_BASE_JQL (or a scope file, AIATM_JIRA_CONFIG_FILE) is required.
#                                       The live profile mounts the login at AIATM_ACLI_CONFIG_DIR (default ~/.config/acli)
#                                       read-only. The mock profile uses a fake acli over the mock JIRA, and never the login
#   AIATM_TRACKER_FILE=path             file tracker only: the ticket file on this host, default
#                                       stacks/ticket-agent/data/tickets/tickets.yaml (copied from the sample
#                                       in seeds/file-tracker when missing). The extension picks the format,
#                                       and tickets.json is the json sample
#   AIATM_OLLAMA=host                   live only: use the Ollama on this host through ollama-relay
#                                       instead of starting one in compose. AIATM_OLLAMA_RELAY=skip leaves the
#                                       relay out when something already forwards the host's Ollama to
#                                       host.docker.internal:<port> (for example another copy of this stack).
#                                       The host's Ollama needs OLLAMA_CONTEXT_LENGTH=32768, because the
#                                       harness and the plan call cannot set a context per request
#   AIATM_OLLAMA_HOST_PORT              AIATM_OLLAMA=host only: the port of the host's Ollama, default 11434
#   AIATM_MODEL_PLAN, AIATM_MODEL_IMPLEMENT
#                                       override the models of the profile; both stacks get the same values
#   AIATM_STACK_SUFFIX=-x               runs a second, isolated copy: project names, networks and the
#                                       stack-state file get the suffix, Traefik is left out (n8n is on
#                                       AIATM_N8N_HOST_PORT), and the ports must be set too (AIATM_N8N_HOST_PORT,
#                                       AIATM_TEMPORAL_PORT, AIATM_TEMPORAL_UI_PORT, AIATM_WRAPPER_PORT,
#                                       AIATM_MOCK_APIS_PORT, AIATM_GATEWAY_PORT, AIATM_LOCAL_BACKEND_PORT
#                                       with a local backend, and AIATM_JIRA_TRACKER_PORT with the jira tracker)
#                                       An isolated copy has its own n8n: its owner and API key are created on the
#                                       first `up` and kept in stacks/.n8n-api-key<suffix>, unless N8N_API_KEY is set
#   AIATM_N8N_ENV_FILE, AIATM_AGENT_ENV_FILE
#                                       the gitignored env files, default stacks/n8n/.env and
#                                       stacks/ticket-agent/.env
#
# The product agent never runs on a Claude subscription: `up` refuses when CLAUDE_CODE_OAUTH_TOKEN, or a value
# that is an OAuth token, is in the shell or an env file, and when a real Anthropic key sits next to a model
# that is not an `anthropic/` one. The runner applies the same rule at its own start.
#
# Secrets stay in the gitignored env files. The profile's own settings come from live.env or mock.env in
# each stack, passed after .env so the profile wins for every name it defines. `mock` unsets the real
# secret names in this shell, so no real token reaches its containers or its n8n credentials.
#
# Switching profile or either backend recreates the Temporal volume, so the run list never mixes histories
# whose ticket ids and branches belong to different systems. It refuses while a run is still going,
# unless --force is given.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROFILE_NAME="${1:-}"
ACTION="${2:-}"
FORCE=false
[ "${3:-}" = "--force" ] && FORCE=true
case "$PROFILE_NAME:$ACTION" in
  live:up | live:down | live:status | mock:up | mock:down | mock:status) ;;
  *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac

SUFFIX="${AIATM_STACK_SUFFIX:-}"
export AIATM_NETWORK="${AIATM_NETWORK:-ai-atm$SUFFIX}"
export AIATM_N8N_DEFAULT_NETWORK="${AIATM_N8N_DEFAULT_NETWORK:-n8n-compose_default$SUFFIX}"
AIATM_TRACKER_BACKEND="${AIATM_TRACKER_BACKEND:-github}"
AIATM_CODEHOST_BACKEND="${AIATM_CODEHOST_BACKEND:-github}"
AIATM_N8N_ENV_FILE="${AIATM_N8N_ENV_FILE:-$ROOT/stacks/n8n/.env}"
AIATM_AGENT_ENV_FILE="${AIATM_AGENT_ENV_FILE:-$ROOT/stacks/ticket-agent/.env}"
source "$ROOT/scripts/lib/env-names.sh"
reject_old_env_names "$AIATM_N8N_ENV_FILE" "$AIATM_AGENT_ENV_FILE"
STATE_FILE="$ROOT/stacks/.stack-state$SUFFIX"
AIATM_WRAPPER_PORT="${AIATM_WRAPPER_PORT:-8100}"
TEMPORAL_PROJECT="temporal$SUFFIX"
N8N_PROJECT="n8n-compose$SUFFIX"
AGENT_PROJECT="ticket-agent$SUFFIX"

# NAME=value lines of an env file, ignoring comments. Prints the value of one name.
file_value() {
  local value
  [ -f "$2" ] || return 0
  value="$({ grep -E "^$1=" "$2" || true; } | tail -n1 | cut -d= -f2-)"
  # compose accepts a quoted value, so a quoted one has to read the same here
  value="${value#\"}"; value="${value%\"}"; value="${value#\'}"; value="${value%\'}"
  printf '%s' "$value"
}

compose() {  # compose <stack> <project> <args...>
  local stack="$1" project="$2" env_file files=()
  shift 2
  if [ "$stack" = n8n ]; then env_file="$AIATM_N8N_ENV_FILE"; else env_file="$AIATM_AGENT_ENV_FILE"; fi
  files=(-f "$ROOT/stacks/$stack/compose.yaml")
  if [ "$stack" = ticket-agent ] && [ "$GPU" = true ]; then files+=(-f "$ROOT/stacks/ticket-agent/compose.gpu.yaml"); fi
  local envs=()
  [ -f "$env_file" ] && envs+=(--env-file "$env_file")
  [ -f "$ROOT/stacks/$stack/$PROFILE_NAME.env" ] && envs+=(--env-file "$ROOT/stacks/$stack/$PROFILE_NAME.env")
  docker compose -p "$project" "${files[@]}" "${envs[@]}" "$@"
}

GPU=false
if [ "$PROFILE_NAME" = live ] && [ "${AIATM_OLLAMA:-local}" != host ] && command -v nvidia-smi >/dev/null 2>&1; then GPU=true; fi

# The models are one setting for the plan call in n8n, the worker and the runner.
profile_model() {
  local name="$1" value
  value="${!name:-}"
  [ -n "$value" ] || value="$(file_value "$name" "$ROOT/stacks/ticket-agent/$PROFILE_NAME.env")"
  [ -n "$value" ] || value="$(file_value "$name" "$AIATM_AGENT_ENV_FILE")"
  printf '%s' "$value"
}

if [ "$PROFILE_NAME" = mock ]; then
  # The profile defines a dummy for each of these. Unsetting the real values first means a token in
  # the caller's shell cannot outrank them.
  unset GITHUB_API_URL GITLAB_URL GITLAB_PROJECT GITHUB_TOKEN GITLAB_TOKEN AIATM_GIT_TOKEN AIATM_JIRA_API_TOKEN ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN
  # The mock profile reads no JIRA login: it has a fake acli, and the mount is an empty directory.
  unset AIATM_ACLI_BIN AIATM_ACLI_LOGIN_DIR AIATM_ACLI_CONFIG_DIR
fi
AIATM_MODEL_PLAN="$(profile_model AIATM_MODEL_PLAN)"
AIATM_MODEL_IMPLEMENT="$(profile_model AIATM_MODEL_IMPLEMENT)"
export AIATM_MODEL_PLAN AIATM_MODEL_IMPLEMENT AIATM_TRACKER_BACKEND AIATM_CODEHOST_BACKEND

if [ "$PROFILE_NAME" = live ] && [ "${AIATM_OLLAMA:-local}" = host ]; then
  export AIATM_OLLAMA_HOST_PORT="${AIATM_OLLAMA_HOST_PORT:-11434}"
  # Only the inference gateway reaches Ollama, and it reads this one setting.
  export AIATM_OLLAMA_HOST="${AIATM_OLLAMA_HOST:-http://host.docker.internal:$AIATM_OLLAMA_HOST_PORT}"
fi

# Where the Dev drawer points a person at Temporal and n8n, as a browser on this host reaches them.
export AIATM_TEMPORAL_UI_URL="${AIATM_TEMPORAL_UI_URL:-http://localhost:${AIATM_TEMPORAL_UI_PORT:-8233}}"
if [ -z "$SUFFIX" ]; then export AIATM_N8N_PUBLIC_URL="${AIATM_N8N_PUBLIC_URL:-http://localhost}"; else export AIATM_N8N_PUBLIC_URL="${AIATM_N8N_PUBLIC_URL:-http://localhost:${AIATM_N8N_HOST_PORT:-5678}}"; fi

# Refuses before anything starts when a Claude subscription, or a real key beside a local model, is configured.
refuse_subscription() {
  local file name value hit="" implement_is_anthropic=false
  [ "${AIATM_MODEL_IMPLEMENT#anthropic/}" = "$AIATM_MODEL_IMPLEMENT" ] || implement_is_anthropic=true
  for name in CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; do
    for file in "$AIATM_AGENT_ENV_FILE" "$AIATM_N8N_ENV_FILE" /dev/null; do
      value="${!name:-}"; [ -n "$value" ] || value="$(file_value "$name" "$file")"
      [ -n "$value" ] || continue
      case "$name:$value" in
        CLAUDE_CODE_OAUTH_TOKEN:* | *:*sk-ant-oat*) hit="$name holds a Claude subscription (OAuth) token" ;;
        ANTHROPIC_API_KEY:sk-ant-*) $implement_is_anthropic || hit="ANTHROPIC_API_KEY is a real Anthropic key, but AIATM_MODEL_IMPLEMENT=$AIATM_MODEL_IMPLEMENT is not an anthropic/ model" ;;
        ANTHROPIC_AUTH_TOKEN:sk-ant-*) hit="ANTHROPIC_AUTH_TOKEN is a real Anthropic token" ;;
      esac
    done
  done
  [ -z "$hit" ] || { echo "refusing: $hit. The ticket agent never runs on a Claude subscription. Remove it, or use AIATM_MODEL_IMPLEMENT=anthropic/<model> with an API key." >&2; exit 1; }
}

# The runner's git settings follow the code host.
if [ "$AIATM_CODEHOST_BACKEND" = github ] && [ "$PROFILE_NAME" = live ]; then
  repo="${AIATM_GITHUB_REPO:-$(file_value AIATM_GITHUB_REPO "$AIATM_AGENT_ENV_FILE")}"
  repo="${repo:-AndoNorth/ai-atm-sandbox}"
  export AIATM_GITHUB_REPO="$repo"
fi

# A GitLab code host is one project on one server: n8n reads GITLAB_URL and GITLAB_PROJECT, and the runner clones and
# pushes over HTTPS with the project access token, for which GitLab takes the username oauth2. The mock profile serves
# the project itself (stacks/n8n/mock.env), and its runner pushes to the bare repo like every mock run.
if [ "$AIATM_CODEHOST_BACKEND" = gitlab ] && [ "$PROFILE_NAME" = live ]; then
  GITLAB_PROJECT="${GITLAB_PROJECT:-$(file_value GITLAB_PROJECT "$AIATM_AGENT_ENV_FILE")}"
  GITLAB_URL="${GITLAB_URL:-$(file_value GITLAB_URL "$AIATM_AGENT_ENV_FILE")}"
  GITLAB_URL="${GITLAB_URL:-https://gitlab.com}"
  GITLAB_URL="${GITLAB_URL%/}"
  [ -n "$GITLAB_PROJECT" ] || { echo "refusing: AIATM_CODEHOST_BACKEND=gitlab needs GITLAB_PROJECT, the group/name path of the sandbox project, in the environment or in $AIATM_AGENT_ENV_FILE" >&2; exit 1; }
  [ "$AIATM_TRACKER_BACKEND" != github ] || { echo "refusing: AIATM_CODEHOST_BACKEND=gitlab on the live profile would send the one AIATM_GIT_TOKEN (the GitLab token) to GitHub through the GitHub tracker, so set AIATM_TRACKER_BACKEND=file" >&2; exit 1; }
  # The projects the run targets name (python/targets.yaml) are the only others n8n may reach, besides GITLAB_PROJECT.
  GITLAB_PROJECTS="${GITLAB_PROJECTS:-$(sed -n 's/^[^#]*project: *\([A-Za-z0-9_.\/-]*\).*/\1/p' "$ROOT/python/targets.yaml" | sort -u | paste -sd, -)}"
  export GITLAB_PROJECT GITLAB_PROJECTS GITLAB_URL
  export AIATM_GIT_CLONE_URL="$GITLAB_URL/$GITLAB_PROJECT.git" AIATM_GIT_USERNAME=oauth2
fi

# The file tracker and the local code host are answered by one service, local-backend, on the ai-atm network.
# Everything they need is chosen here, before any stack starts, because n8n reads its base URLs at creation.
LOCAL_BACKEND_URL="http://local-backend:8300"
AIATM_LOCAL_BACKEND_PORT="${AIATM_LOCAL_BACKEND_PORT:-8300}"
PROFILES="$PROFILE_NAME"
[ "$AIATM_TRACKER_BACKEND" != file ] || PROFILES="$PROFILES,file-tracker"
[ "$AIATM_CODEHOST_BACKEND" != local ] || PROFILES="$PROFILES,local-git"

# One setting of the profile: the shell, then the profile's env file, then the agent .env.
profile_setting() {
  local value="${!1:-}"
  [ -n "$value" ] || value="$(file_value "$1" "$ROOT/stacks/ticket-agent/$PROFILE_NAME.env")"
  [ -n "$value" ] || value="$(file_value "$1" "$AIATM_AGENT_ENV_FILE")"
  printf '%s' "$value"
}

# The JIRA tracker is served by jira-tracker on the ai-atm network, from acli, and only reads.
JIRA_TRACKER_URL="http://jira-tracker:8300"
AIATM_JIRA_TRACKER_PORT="${AIATM_JIRA_TRACKER_PORT:-8310}"
[ "$AIATM_TRACKER_BACKEND" != jira ] || PROFILES="$PROFILES,jira-tracker"

use_jira_tracker() {
  [ "$AIATM_TRACKER_BACKEND" = jira ] || return 0
  local config_name cache_name source
  if [ "$PROFILE_NAME" = live ] && [ -n "$(profile_setting AIATM_JIRA_DEMO_NO_LABEL)" ]; then
    echo "AIATM_JIRA_DEMO_NO_LABEL is refused in the live profile: it waives the opt-in label, and real runs always filter by label." >&2
    exit 1
  fi
  config_name="$(profile_setting AIATM_JIRA_CONFIG_FILE)"
  local config_dir
  config_dir="$(profile_setting AIATM_JIRA_CONFIG_DIR)"
  if [ "$PROFILE_NAME" = mock ] && [ -z "$config_name" ]; then
    # The mock JIRA has teams, sprints and statuses, and its scope file is the one the mock profile reads.
    config_name=jira-scope.yaml
    config_dir="${config_dir:-$ROOT/seeds}"
  fi
  [ -n "$(profile_setting AIATM_JIRA_BASE_JQL)" ] || [ -n "$config_name" ] || {
    echo "AIATM_TRACKER_BACKEND=jira needs AIATM_JIRA_BASE_JQL, the scope of every read (for example: project = STX AND \"Team\" = Backend), or a scope file named by AIATM_JIRA_CONFIG_FILE. Set it in stacks/ticket-agent/.env." >&2
    exit 1
  }
  local dir
  source="$(profile_setting AIATM_JIRA_SOURCE)"
  # The mock profile has a fake acli, and a replay asks JIRA nothing, so neither reads the login.
  if [ "$PROFILE_NAME" = mock ] || [ "$source" = cache ]; then
    dir="$ROOT/stacks/ticket-agent/data/acli-none"
    mkdir -p "$dir"
  else
    dir="${AIATM_ACLI_CONFIG_DIR:-$HOME/.config/acli}"
    [ -f "$dir/jira_config.yaml" ] || {
      echo "no acli login at $dir. Log in once on this machine with: acli jira auth login (docs/dev-env-setup.md#the-jira-tracker-acli)." >&2
      exit 1
    }
  fi
  # The scope file and the snapshot are named as a file in AIATM_JIRA_CONFIG_DIR, and the service sees them as /jira-config.
  config_dir="${config_dir:-$ROOT/stacks/ticket-agent/data/jira-none}"
  mkdir -p "$config_dir"
  [ -z "$config_name" ] || export AIATM_JIRA_CONFIG_FILE="/jira-config/$config_name"
  cache_name="$(profile_setting AIATM_JIRA_CACHE_FILE)"
  # A replay reads its snapshot from the read-only config directory. Otherwise the cache is written to a scratch directory.
  if [ -n "$cache_name" ]; then
    if [ "$source" = cache ]; then export AIATM_JIRA_CACHE_FILE="/jira-config/$cache_name"; else export AIATM_JIRA_CACHE_FILE="/jira-cache/$cache_name"; fi
  fi
  export AIATM_JIRA_CONFIG_DIR="$config_dir" AIATM_JIRA_SOURCE="$source"
  for name in AIATM_JIRA_DEMO_NO_LABEL AIATM_JIRA_SANDBOX_LABEL AIATM_JIRA_GROUP AIATM_JIRA_SPRINT AIATM_JIRA_CACHE_TTL_S AIATM_JIRA_LIST_LIMIT; do
    export "$name=$(profile_setting "$name")"
  done
  # The service runs as this user, because the login files are this user's and private to it.
  export AIATM_TRACKER_BASE_URL="$JIRA_TRACKER_URL" AIATM_ACLI_CONFIG_DIR="$dir" AIATM_JIRA_TRACKER_PORT AIATM_LOCAL_UID AIATM_LOCAL_GID
  AIATM_LOCAL_UID="$(id -u)" AIATM_LOCAL_GID="$(id -g)"
}

use_local_backends() {
  if [ "$AIATM_TRACKER_BACKEND" = file ]; then
    local file="${AIATM_TRACKER_FILE:-$ROOT/stacks/ticket-agent/data/tickets/tickets.yaml}" sample
    case "$file" in /*) ;; *) file="$PWD/$file" ;; esac
    mkdir -p "$(dirname "$file")"
    if [ ! -f "$file" ]; then
      sample="$ROOT/seeds/file-tracker/$(basename "$file")"
      [ -f "$sample" ] || { echo "no ticket file $file, and seeds/file-tracker has no sample named $(basename "$file")" >&2; exit 1; }
      cp "$sample" "$file"
      echo "created $file from its sample"
    fi
    # The service runs as this user, so a rewrite keeps the file editable here. Its directory is mounted
    # whole, because a rewrite replaces the file by rename.
    export AIATM_TICKETS_DIR AIATM_TRACKER_FILE_NAME AIATM_TRACKER_BASE_URL
    AIATM_TICKETS_DIR="$(dirname "$file")" AIATM_TRACKER_FILE_NAME="$(basename "$file")" AIATM_TRACKER_BASE_URL="$LOCAL_BACKEND_URL"
  fi
  if [ "$AIATM_CODEHOST_BACKEND" = local ]; then
    # The runner clones and pushes to the repo by path, with no token, and mounts that repo alone.
    export AIATM_CODEHOST_BASE_URL="$LOCAL_BACKEND_URL" AIATM_GIT_CLONE_URL=/git/repo.git AIATM_RUNNER_GIT_MOUNT=local_repo:/git/repo.git AIATM_RUNNER_GIT_TOKEN=
  fi
  export AIATM_LOCAL_UID AIATM_LOCAL_GID AIATM_LOCAL_BACKEND_PORT
  AIATM_LOCAL_UID="$(id -u)" AIATM_LOCAL_GID="$(id -g)"
}

agent_services() {
  if [ "$PROFILE_NAME" = live ] && [ "${AIATM_OLLAMA:-local}" = host ]; then
    # Naming the services turns on the host-ollama profile and leaves the compose ollama out.
    if [ "${AIATM_OLLAMA_RELAY:-}" = skip ]; then echo wrapper worker agent-runner; else echo wrapper worker agent-runner ollama-relay; fi
    if [ "$AIATM_TRACKER_BACKEND" = file ] || [ "$AIATM_CODEHOST_BACKEND" = local ]; then echo local-backend; fi
    if [ "$AIATM_TRACKER_BACKEND" = jira ]; then echo jira-tracker; fi
  fi
}

active_runs() {
  # The wrapper counts the runs that are not finished from Temporal visibility, so it needs no worker.
  local key
  key="$(file_value AIATM_INTEGRATION_KEY "$AIATM_AGENT_ENV_FILE")"
  local n
  n="$(curl -fs -m 5 -H "X-Integration-Key: $key" "http://localhost:$AIATM_WRAPPER_PORT/runs/active" 2>/dev/null | jq -r '.active // 0' 2>/dev/null || true)"
  echo "${n:-0}"
}

remember() { printf 'profile=%s\ntracker=%s\ncodehost=%s\n' "$PROFILE_NAME" "$AIATM_TRACKER_BACKEND" "$AIATM_CODEHOST_BACKEND" >"$STATE_FILE"; }

# A fresh clone has no env files, and compose refuses to start without the secrets in them. Make them from the examples
# with fresh random keys, once, so `./scripts/stack.sh mock up` works with nothing set up by hand. Files that exist are
# never touched, and a file named by AIATM_N8N_ENV_FILE or AIATM_AGENT_ENV_FILE is the caller's to make.
make_env_files() {
  # One of them present means someone set it up: their keys stay, and a missing half is theirs to make.
  [ -f "$AIATM_N8N_ENV_FILE" ] || [ -f "$AIATM_AGENT_ENV_FILE" ] && return 0
  [ "$AIATM_N8N_ENV_FILE" = "$ROOT/stacks/n8n/.env" ] && [ "$AIATM_AGENT_ENV_FILE" = "$ROOT/stacks/ticket-agent/.env" ] || return 0
  command -v openssl >/dev/null || { echo "openssl is needed to make the env files" >&2; exit 1; }
  local key
  key="$(openssl rand -hex 24)"
  (
    umask 077
    cp "$ROOT/stacks/n8n/.env.example" "$AIATM_N8N_ENV_FILE"
    cp "$ROOT/stacks/ticket-agent/.env.example" "$AIATM_AGENT_ENV_FILE"
    sed -i "s/^AIATM_INTEGRATION_KEY=.*/AIATM_INTEGRATION_KEY=$key/; s/^N8N_ENCRYPTION_KEY=.*/N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)/; s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 16)/; s/^POSTGRES_NON_ROOT_PASSWORD=.*/POSTGRES_NON_ROOT_PASSWORD=$(openssl rand -hex 16)/" "$AIATM_N8N_ENV_FILE"
    sed -i "s/^AIATM_INTEGRATION_KEY=.*/AIATM_INTEGRATION_KEY=$key/; s/^AIATM_REDEEM_KEY=.*/AIATM_REDEEM_KEY=$(openssl rand -hex 24)/" "$AIATM_AGENT_ENV_FILE"
  )
  echo "made $AIATM_N8N_ENV_FILE and $AIATM_AGENT_ENV_FILE with fresh random keys"
}

case "$ACTION" in
  status)
    for pair in "temporal:$TEMPORAL_PROJECT" "n8n:$N8N_PROJECT" "ticket-agent:$AGENT_PROJECT"; do
      echo "== ${pair%%:*}"
      compose "${pair%%:*}" "${pair##*:}" ps --format 'table {{.Service}}\t{{.State}}\t{{.Ports}}' || true
    done
    [ -f "$STATE_FILE" ] && { echo "== last profile"; cat "$STATE_FILE"; }
    ;;

  down)
    compose ticket-agent "$AGENT_PROJECT" --profile '*' down --remove-orphans
    compose n8n "$N8N_PROJECT" down --remove-orphans
    compose temporal "$TEMPORAL_PROJECT" down --remove-orphans
    ;;

  up)
    make_env_files
    refuse_subscription
    # Compose creates a missing bind-mount source as root, so the default mirror directory is made here, as this user,
    # before any compose call. Otherwise data/ is root-owned and the file tracker cannot make data/tickets.
    mkdir -p "$ROOT/stacks/ticket-agent/data/mirrors"
    use_local_backends
    use_jira_tracker
    docker network inspect "$AIATM_NETWORK" >/dev/null 2>&1 || docker network create "$AIATM_NETWORK" >/dev/null
    want="profile=$PROFILE_NAME
tracker=$AIATM_TRACKER_BACKEND
codehost=$AIATM_CODEHOST_BACKEND"
    if [ -f "$STATE_FILE" ] && [ "$(cat "$STATE_FILE")" != "$want" ]; then
      echo "profile or backend changed since the last start: Temporal history will be reset"
      if [ "$FORCE" != true ] && [ "$(active_runs)" -gt 0 ]; then
        echo "refusing: $(active_runs) run(s) are still going. Finish them, or pass --force." >&2
        exit 1
      fi
      compose ticket-agent "$AGENT_PROJECT" --profile '*' down --remove-orphans
      compose temporal "$TEMPORAL_PROJECT" down --remove-orphans -v
    fi

    compose temporal "$TEMPORAL_PROJECT" up -d --wait
    if [ -n "$SUFFIX" ]; then
      AIATM_TRAEFIK_ENABLE=false compose n8n "$N8N_PROJECT" up -d --wait postgres n8n
    else
      compose n8n "$N8N_PROJECT" up -d --wait
    fi
    # shellcheck disable=SC2046
    COMPOSE_PROFILES="$PROFILES" compose ticket-agent "$AGENT_PROJECT" up -d --build $(agent_services)
    remember
    if [ "$AIATM_TRACKER_BACKEND" = file ] || [ "$AIATM_CODEHOST_BACKEND" = local ]; then
      for _ in $(seq 1 90); do curl -fs -m 2 "http://localhost:$AIATM_LOCAL_BACKEND_PORT/healthz" >/dev/null 2>&1 && break; sleep 1; done
    fi
    if [ "$AIATM_TRACKER_BACKEND" = jira ]; then
      for _ in $(seq 1 90); do curl -fs -m 2 "http://localhost:$AIATM_JIRA_TRACKER_PORT/healthz" >/dev/null 2>&1 && break; sleep 1; done
    fi

    # What the deploy script sees. Mock gets the profile's dummies, so a real token never reaches its
    # n8n credentials. Live gets the real ones from the gitignored env files (AIATM_GIT_TOKEN, which the deploy script maps to the code host tool variable).
    export AIATM_INTEGRATION_KEY="${AIATM_INTEGRATION_KEY:-$(file_value AIATM_INTEGRATION_KEY "$AIATM_N8N_ENV_FILE")}"
    if [ "$PROFILE_NAME" = mock ]; then
      export AIATM_GIT_TOKEN
      AIATM_GIT_TOKEN="$(file_value AIATM_GIT_TOKEN "$ROOT/stacks/n8n/mock.env")"
    else
      export AIATM_GIT_TOKEN
      AIATM_GIT_TOKEN="${AIATM_GIT_TOKEN:-$(file_value AIATM_GIT_TOKEN "$AIATM_AGENT_ENV_FILE")}"
    fi
    export AIATM_N8N_URL="${AIATM_N8N_URL:-http://localhost:${AIATM_N8N_HOST_PORT:-5678}}"
    # An isolated copy has an n8n of its own, which the API key of the main one does not open. It gets its own
    # owner and key the first time, kept in a gitignored file so the next `up` finds it again.
    if [ -n "$SUFFIX" ] && [ -z "${N8N_API_KEY:-}" ]; then
      KEY_FILE="$ROOT/stacks/.n8n-api-key$SUFFIX"
      [ -s "$KEY_FILE" ] || { (umask 077; "$ROOT/scripts/bootstrap-n8n-owner.sh" >"$KEY_FILE"); echo "created the n8n owner and API key of this copy ($KEY_FILE)"; }
      export N8N_API_KEY
      N8N_API_KEY="$(cat "$KEY_FILE")"
    fi
    # n8n has no healthcheck of its own: a recreated container is "running" well before its public API
    # answers, and /healthz comes up earlier still, so wait for the API.
    if [ -n "${N8N_API_KEY:-}" ]; then
      for _ in $(seq 1 120); do
        curl -fs -m 3 -H "X-N8N-API-KEY: $N8N_API_KEY" "$AIATM_N8N_URL/api/v1/workflows?limit=1" >/dev/null 2>&1 && break
        sleep 1
      done
    else
      for _ in $(seq 1 90); do curl -fs -m 2 "$AIATM_N8N_URL/healthz" >/dev/null 2>&1 && break; sleep 1; done
    fi
    "$ROOT/scripts/deploy-workflows.sh"
    echo "$PROFILE_NAME stack is up (tracker: $AIATM_TRACKER_BACKEND, codehost: $AIATM_CODEHOST_BACKEND)"
    ;;
esac
