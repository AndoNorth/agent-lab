#!/usr/bin/env bash
# stack.sh
#
# Starts or stops the three stacks (Temporal, n8n, ticket-agent) in one profile, then deploys the n8n
# workflows for the selected backends.
#
#   live  - real GitHub (the repo in SFCT_GITHUB_REPO, or the GitLab project in GITLAB_PROJECT with
#           SFCT_CODEHOST_BACKEND=gitlab) and a real Ollama, or with SFCT_MOCK_DISPATCH_KEY and Claude models the stand-in
#           dispatch host running the real claude on a person's own token, and no Ollama
#   mock  - GitHub- and GitLab-shaped fakes, a bare git remote and a canned LLM: no network, no GPU, no token
#
# Usage:
#   ./scripts/stack.sh <live|mock> <up|down|status> [--force]
#
# Environment (shell variables rank above the env files, so these choose the providers):
#   SFCT_ENGINE_VERSION                the engine version baked into the app images (wrapper and worker), default read from the git tags
#   SFCT_TRACKER_BACKEND, SFCT_CODEHOST_BACKEND
#                                       which backend serves each port, default github. `gitlab` (the code host
#                                       only) opens the merge request on the GitLab project named by GITLAB_PROJECT
#                                       and GITLAB_URL (default https://gitlab.com), and the runner pushes to it
#                                       over HTTPS with SFCT_GIT_TOKEN. `file` (a json or
#                                       yaml ticket file) and `local` (a bare repo with an MR record per
#                                       branch) need no account: local-backend serves them, and the
#                                       file-tracker and local-git compose profiles are added for you
#                                       `jira` reads tickets from JIRA through acli, read-only: jira-tracker serves it, the
#                                       jira-tracker compose profile is added for you, and SFCT_JIRA_BASE_JQL (or a scope file, SFCT_JIRA_CONFIG_FILE) is required.
#                                       The live profile mounts the login at SFCT_ACLI_CONFIG_DIR (default ~/.config/acli)
#                                       read-only. The mock profile uses a fake acli over the mock JIRA, and never the login
#   SFCT_LOCAL_GIT_SEED=head           local code host only: seed its repo from this checkout's HEAD (git archive) instead of the
#                                       sample package, so a mock run edits this repo's own files. An `up` whose seed differs from the last local one recreates the repo volumes
#   SFCT_TRACKER_FILE=path             file tracker only: the ticket file on this host, default
#                                       stacks/ticket-agent/data/tickets/tickets.yaml (copied from the sample
#                                       in seeds/file-tracker when missing). The extension picks the format,
#                                       and tickets.json is the json sample
#   SFCT_OLLAMA=host                   live only: use the Ollama on this host through ollama-relay
#                                       instead of starting one in compose. SFCT_OLLAMA_RELAY=skip leaves the
#                                       relay out when something already forwards the host's Ollama to
#                                       host.docker.internal:<port> (for example another copy of this stack).
#                                       The host's Ollama needs OLLAMA_CONTEXT_LENGTH=32768, because the
#                                       harness and the plan call cannot set a context per request
#   SFCT_OLLAMA_HOST_PORT              SFCT_OLLAMA=host only: the port of the host's Ollama, default 11434
#   SFCT_MODEL_PLAN, SFCT_MODEL_IMPLEMENT
#                                       override the models of the profile; both stacks get the same values
#   SFCT_MOCK_DISPATCH_KEY=path        mock, or live with SFCT_DISPATCH_CLAUDE=real: also start the stand-in dispatch host (the `dispatch` compose profile: sshd,
#                                       git, hc and a fake claude, holding a throwaway git copy of workspace-template/ and a
#                                       clone of this repo's HEAD, which each run builds its workspace from) and run the agent
#                                       with SFCT_HARNESS=agent_runner.harness.hc_dispatch:factory against it, with
#                                       SFCT_HC_BASH=1 unless set, so a writing session can run the repo's tests.
#                                       The path is a private key (its .pub is the one the host accepts), which the runner
#                                       mounts. On mock it needs no account and no Claude token. Unset, the profile is unchanged.
#                                       On live the stand-in always runs the real claude (SFCT_DISPATCH_CLAUDE=real is required, so the
#                                       fake never writes to a real repo), and when neither SFCT_MODEL_PLAN nor SFCT_MODEL_IMPLEMENT is an
#                                       ollama/ model, the compose Ollama and its model pull are left out
#   SFCT_DISPATCH_CLAUDE=real          with SFCT_MOCK_DISPATCH_KEY: the stand-in runs the runner image's own claude (the same
#                                       pinned Claude Code) instead of the fake, so its runs need a person's own Claude token
#                                       and reach Anthropic. fake, the default, needs no token. Switching it rebuilds and
#                                       recreates the stand-in, whose new host keys the runner does not trust until it is recreated too
#   SFCT_STACK_SUFFIX=-x               runs a second, isolated copy: project names, networks and the
#                                       stack-state file get the suffix, Traefik is left out (n8n is on
#                                       SFCT_N8N_HOST_PORT), and the ports must be set too (SFCT_N8N_HOST_PORT,
#                                       SFCT_TEMPORAL_PORT, SFCT_TEMPORAL_UI_PORT, SFCT_WRAPPER_PORT,
#                                       SFCT_MOCK_APIS_PORT, SFCT_GATEWAY_PORT, SFCT_LOCAL_BACKEND_PORT
#                                       with a local backend, and SFCT_JIRA_TRACKER_PORT with the jira tracker)
#                                       An isolated copy has its own n8n: its owner and API key are created on the
#                                       first `up` and kept in stacks/.n8n-api-key<suffix>, unless N8N_API_KEY is set;
#                                       the instance MCP token goes beside it in stacks/.n8n-mcp-token<suffix>,
#                                       and a mock copy deploys its workflows with availableInMCP
#   SFCT_N8N_ENV_FILE, SFCT_AGENT_ENV_FILE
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
# `up` creates the network the stacks share (SFCT_NETWORK) when it is missing, and `down` removes that network again once
# no container, running or stopped, is on it. An `ai-atm` made by hand with `docker network create` is left in place.
#
# `up` of an isolated copy records this checkout's path on the volume agent-lab-checkout<suffix>
# (scripts/lib/stack-checkout.sh). `down` keeps it with the copy's other volumes and the images `up` built, and the
# verify skill's prune-stale.sh reads it to remove them once the checkout is deleted.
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

SUFFIX="${SFCT_STACK_SUFFIX:-}"
export SFCT_NETWORK="${SFCT_NETWORK:-ai-atm$SUFFIX}"
export SFCT_N8N_DEFAULT_NETWORK="${SFCT_N8N_DEFAULT_NETWORK:-n8n-compose_default$SUFFIX}"
SFCT_TRACKER_BACKEND="${SFCT_TRACKER_BACKEND:-github}"
SFCT_CODEHOST_BACKEND="${SFCT_CODEHOST_BACKEND:-github}"
SFCT_N8N_ENV_FILE="${SFCT_N8N_ENV_FILE:-$ROOT/stacks/n8n/.env}"
SFCT_AGENT_ENV_FILE="${SFCT_AGENT_ENV_FILE:-$ROOT/stacks/ticket-agent/.env}"
source "$ROOT/scripts/lib/env-names.sh"
source "$ROOT/scripts/lib/stack-network.sh"
source "$ROOT/scripts/lib/stack-checkout.sh"
reject_old_env_names "$SFCT_N8N_ENV_FILE" "$SFCT_AGENT_ENV_FILE"
STATE_FILE="$ROOT/stacks/.stack-state$SUFFIX"
SFCT_WRAPPER_PORT="${SFCT_WRAPPER_PORT:-8100}"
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

# One engine version for the app images (wrapper and worker) and the web build, read from the git tags (python/engine_version.py).
export SFCT_ENGINE_VERSION="${SFCT_ENGINE_VERSION:-$(python3 "$ROOT/python/engine_version.py" 2>/dev/null || echo 0.0.0+unknown)}"

compose() {  # compose <stack> <project> <args...>
  local stack="$1" project="$2" env_file files=()
  shift 2
  if [ "$stack" = n8n ]; then env_file="$SFCT_N8N_ENV_FILE"; else env_file="$SFCT_AGENT_ENV_FILE"; fi
  files=(-f "$ROOT/stacks/$stack/compose.yaml")
  if [ "$stack" = ticket-agent ] && [ "$GPU" = true ]; then files+=(-f "$ROOT/stacks/ticket-agent/compose.gpu.yaml"); fi
  local envs=()
  [ -f "$env_file" ] && envs+=(--env-file "$env_file")
  [ -f "$ROOT/stacks/$stack/$PROFILE_NAME.env" ] && envs+=(--env-file "$ROOT/stacks/$stack/$PROFILE_NAME.env")
  docker compose -p "$project" "${files[@]}" "${envs[@]}" "$@"
}

GPU=false

# The models are one setting for the plan call in n8n, the worker and the runner.
profile_model() {
  local name="$1" value
  value="${!name:-}"
  [ -n "$value" ] || value="$(file_value "$name" "$ROOT/stacks/ticket-agent/$PROFILE_NAME.env")"
  [ -n "$value" ] || value="$(file_value "$name" "$SFCT_AGENT_ENV_FILE")"
  printf '%s' "$value"
}

if [ "$PROFILE_NAME" = mock ]; then
  # The profile defines a dummy for each of these. Unsetting the real values first means a token in
  # the caller's shell cannot outrank them.
  unset GITHUB_API_URL GITLAB_URL GITLAB_PROJECT GITHUB_TOKEN GITLAB_TOKEN SFCT_GIT_TOKEN SFCT_JIRA_API_TOKEN ANTHROPIC_API_KEY CLAUDE_CODE_OAUTH_TOKEN
  # The mock profile reads no JIRA login: it has a fake acli, and the mount is an empty directory.
  unset SFCT_ACLI_BIN SFCT_ACLI_LOGIN_DIR SFCT_ACLI_CONFIG_DIR
fi
SFCT_MODEL_PLAN="$(profile_model SFCT_MODEL_PLAN)"
SFCT_MODEL_IMPLEMENT="$(profile_model SFCT_MODEL_IMPLEMENT)"
export SFCT_MODEL_PLAN SFCT_MODEL_IMPLEMENT SFCT_TRACKER_BACKEND SFCT_CODEHOST_BACKEND

# The compose Ollama and its model pull are for a live profile with a local model. A Claude model on the stand-in dispatch
# host has no use for them, and a machine with no GPU could not start them.
uses_compose_ollama() {
  [ "$PROFILE_NAME" = live ] && [ "${SFCT_OLLAMA:-local}" != host ] || return 1
  case "$SFCT_MODEL_PLAN$SFCT_MODEL_IMPLEMENT" in *ollama/*) return 0 ;; esac
  return 1
}
if uses_compose_ollama && command -v nvidia-smi >/dev/null 2>&1; then GPU=true; fi

if [ "$PROFILE_NAME" = live ] && [ "${SFCT_OLLAMA:-local}" = host ]; then
  export SFCT_OLLAMA_HOST_PORT="${SFCT_OLLAMA_HOST_PORT:-11434}"
  # Only the inference gateway reaches Ollama, and it reads this one setting.
  export SFCT_OLLAMA_HOST="${SFCT_OLLAMA_HOST:-http://host.docker.internal:$SFCT_OLLAMA_HOST_PORT}"
fi

# Where the Dev drawer points a person at Temporal and n8n, as a browser on this host reaches them.
export SFCT_TEMPORAL_UI_URL="${SFCT_TEMPORAL_UI_URL:-http://localhost:${SFCT_TEMPORAL_UI_PORT:-8233}}"
if [ -z "$SUFFIX" ]; then export SFCT_N8N_PUBLIC_URL="${SFCT_N8N_PUBLIC_URL:-http://localhost}"; else export SFCT_N8N_PUBLIC_URL="${SFCT_N8N_PUBLIC_URL:-http://localhost:${SFCT_N8N_HOST_PORT:-5678}}"; fi

# Refuses before anything starts when a Claude subscription, or a real key beside a local model, is configured.
refuse_subscription() {
  local file name value hit="" implement_is_anthropic=false
  [ "${SFCT_MODEL_IMPLEMENT#anthropic/}" = "$SFCT_MODEL_IMPLEMENT" ] || implement_is_anthropic=true
  for name in CLAUDE_CODE_OAUTH_TOKEN ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN; do
    for file in "$SFCT_AGENT_ENV_FILE" "$SFCT_N8N_ENV_FILE" /dev/null; do
      value="${!name:-}"; [ -n "$value" ] || value="$(file_value "$name" "$file")"
      [ -n "$value" ] || continue
      case "$name:$value" in
        CLAUDE_CODE_OAUTH_TOKEN:* | *:*sk-ant-oat*) hit="$name holds a Claude subscription (OAuth) token" ;;
        ANTHROPIC_API_KEY:sk-ant-*) $implement_is_anthropic || hit="ANTHROPIC_API_KEY is a real Anthropic key, but SFCT_MODEL_IMPLEMENT=$SFCT_MODEL_IMPLEMENT is not an anthropic/ model" ;;
        ANTHROPIC_AUTH_TOKEN:sk-ant-*) hit="ANTHROPIC_AUTH_TOKEN is a real Anthropic token" ;;
      esac
    done
  done
  [ -z "$hit" ] || { echo "refusing: $hit. The ticket agent never runs on a Claude subscription. Remove it, or use SFCT_MODEL_IMPLEMENT=anthropic/<model> with an API key." >&2; exit 1; }
}

# compose reads a bind source with no leading / or ./ as a named volume, so a relative path, which the docs give, is made absolute.
_thf="${SFCT_TARGETS_HOST_FILE:-$(file_value SFCT_TARGETS_HOST_FILE "$SFCT_AGENT_ENV_FILE")}"
if [ -n "$_thf" ] && [ -f "$_thf" ]; then
  SFCT_TARGETS_HOST_FILE="$(cd "$(dirname "$_thf")" && pwd)/$(basename "$_thf")"
  export SFCT_TARGETS_HOST_FILE
fi
# The runner's git settings follow the code host.
if [ "$SFCT_CODEHOST_BACKEND" = github ] && [ "$PROFILE_NAME" = live ]; then
  repo="${SFCT_GITHUB_REPO:-$(file_value SFCT_GITHUB_REPO "$SFCT_AGENT_ENV_FILE")}"
  repo="${repo:-AndoNorth/ai-atm-sandbox}"
  export SFCT_GITHUB_REPO="$repo"
  # The registry's projects are the repos a run may clone and push to, and SFCT_GIT_TOKEN reaches only the one repo above, so
  # a registry that names another repo would send runs where the token cannot write, or to a repo nobody chose. Only a
  # registry the deployment names is held to it: the shipped python/targets.yaml has no project for the sandbox target.
  targets_file="${SFCT_TARGETS_HOST_FILE:-$(file_value SFCT_TARGETS_HOST_FILE "$SFCT_AGENT_ENV_FILE")}"
  if [ -n "$targets_file" ] && [ "$ACTION" = up ]; then
    [ -f "$targets_file" ] || { echo "refusing: SFCT_TARGETS_HOST_FILE=$targets_file is not a file" >&2; exit 1; }
    while IFS= read -r project; do
      [ "${project,,}" = "${repo,,}" ] \
        || { echo "refusing: $targets_file names the project $project, but SFCT_GITHUB_REPO is $repo. Set both to the one repo the runs are for." >&2; exit 1; }
    done < <(sed -n 's/^[^#]*[[:space:]]project: *\([A-Za-z0-9_.\/-]*\).*/\1/p' "$targets_file" | sort -u)
  fi
fi

# A GitLab code host is one project on one server: n8n reads GITLAB_URL and GITLAB_PROJECT, and the runner clones and
# pushes over HTTPS with the project access token, for which GitLab takes the username oauth2. The mock profile serves
# the project itself (stacks/n8n/mock.env), and its runner pushes to the bare repo like every mock run.
if [ "$SFCT_CODEHOST_BACKEND" = gitlab ] && [ "$PROFILE_NAME" = live ]; then
  GITLAB_PROJECT="${GITLAB_PROJECT:-$(file_value GITLAB_PROJECT "$SFCT_AGENT_ENV_FILE")}"
  GITLAB_URL="${GITLAB_URL:-$(file_value GITLAB_URL "$SFCT_AGENT_ENV_FILE")}"
  GITLAB_URL="${GITLAB_URL:-https://gitlab.com}"
  GITLAB_URL="${GITLAB_URL%/}"
  [ -n "$GITLAB_PROJECT" ] || { echo "refusing: SFCT_CODEHOST_BACKEND=gitlab needs GITLAB_PROJECT, the group/name path of the sandbox project, in the environment or in $SFCT_AGENT_ENV_FILE" >&2; exit 1; }
  [ "$SFCT_TRACKER_BACKEND" != github ] || { echo "refusing: SFCT_CODEHOST_BACKEND=gitlab on the live profile would send the one SFCT_GIT_TOKEN (the GitLab token) to GitHub through the GitHub tracker, so set SFCT_TRACKER_BACKEND=file" >&2; exit 1; }
  # The projects the run targets name (the deployment's SFCT_TARGETS_HOST_FILE, else python/targets.yaml) are the only others n8n may reach, besides GITLAB_PROJECT.
  TARGETS_HOST_FILE="${SFCT_TARGETS_HOST_FILE:-$(file_value SFCT_TARGETS_HOST_FILE "$SFCT_AGENT_ENV_FILE")}"
  TARGETS_HOST_FILE="${TARGETS_HOST_FILE:-$ROOT/python/targets.yaml}"
  GITLAB_PROJECTS="${GITLAB_PROJECTS:-$(sed -n 's/^[^#]*project: *\([A-Za-z0-9_.\/-]*\).*/\1/p' "$TARGETS_HOST_FILE" | sort -u | paste -sd, -)}"
  export GITLAB_PROJECT GITLAB_PROJECTS GITLAB_URL
  export SFCT_GIT_CLONE_URL="$GITLAB_URL/$GITLAB_PROJECT.git" SFCT_GIT_USERNAME=oauth2
fi

# The file tracker and the local code host are answered by one service, local-backend, on the ai-atm network.
# Everything they need is chosen here, before any stack starts, because n8n reads its base URLs at creation.
LOCAL_BACKEND_URL="http://local-backend:8300"
SFCT_LOCAL_BACKEND_PORT="${SFCT_LOCAL_BACKEND_PORT:-8300}"
PROFILES="$PROFILE_NAME"
[ "$SFCT_TRACKER_BACKEND" != file ] || PROFILES="$PROFILES,file-tracker"
[ "$SFCT_CODEHOST_BACKEND" != local ] || PROFILES="$PROFILES,local-git"
# SFCT_LOCAL_GIT_SEED=head seeds the local code host from this checkout's HEAD instead of the sample package, so a run on the
# mock profile edits this repo's own files, the way a run on the repo's real code host would. Only committed work is in it.
# local-git-init seeds a repo that has no base branch, so `up` recreates the local volumes when this setting changes (see $STATE_FILE.seed).
if [ "$ACTION" = up ] && [ "$SFCT_CODEHOST_BACKEND" = local ] && [ "${SFCT_LOCAL_GIT_SEED:-}" = head ]; then
  SFCT_LOCAL_SEED_DIR="$ROOT/stacks/ticket-agent/data/local-seed$SUFFIX"
  rm -rf "$SFCT_LOCAL_SEED_DIR" && mkdir -p "$SFCT_LOCAL_SEED_DIR"
  git -C "$ROOT" archive HEAD | tar -x -C "$SFCT_LOCAL_SEED_DIR" || { echo "refusing: could not export HEAD of $ROOT for SFCT_LOCAL_GIT_SEED=head" >&2; exit 1; }
  export SFCT_LOCAL_SEED_DIR
elif [ -n "${SFCT_LOCAL_GIT_SEED:-}" ] && [ "${SFCT_LOCAL_GIT_SEED:-}" != head ]; then
  echo "refusing: SFCT_LOCAL_GIT_SEED=$SFCT_LOCAL_GIT_SEED, it takes head" >&2; exit 1
fi

# The stand-in dispatch host (mock, or live with the real claude). It sets the harness and the hc settings, which outrank mock.env because they
# are shell variables, so the runner dispatches to the container instead of using canned patches.
if [ -n "${SFCT_MOCK_DISPATCH_KEY:-}" ]; then
  # A live pass writes to a real repo, so the stand-in there must run the real claude on a person's own token: the fake
  # claude would open pull requests of canned patches, and a live platform names its own host with SFCT_HC_SSH_TARGET.
  [ "$PROFILE_NAME" = mock ] || [ "${SFCT_DISPATCH_CLAUDE:-fake}" = real ] \
    || { echo "refusing: SFCT_MOCK_DISPATCH_KEY on the live profile needs SFCT_DISPATCH_CLAUDE=real; a live platform names its own dispatch host with SFCT_HC_SSH_TARGET" >&2; exit 1; }
  [ -f "$SFCT_MOCK_DISPATCH_KEY" ] && [ -f "$SFCT_MOCK_DISPATCH_KEY.pub" ] || { echo "refusing: SFCT_MOCK_DISPATCH_KEY=$SFCT_MOCK_DISPATCH_KEY needs the private key and its .pub beside it" >&2; exit 1; }
  # compose resolves a relative bind source against stacks/ticket-agent/, so the path is made absolute here.
  case "$SFCT_MOCK_DISPATCH_KEY" in /*) ;; *) SFCT_MOCK_DISPATCH_KEY="$PWD/$SFCT_MOCK_DISPATCH_KEY" ;; esac
  PROFILES="$PROFILES,dispatch"
  # The gateway refuses to start with a Claude model and no ANTHROPIC_API_KEY. A run here spends the token its person pasted,
  # on the stand-in host, and never calls the gateway for a model, so without a key of the caller's the gateway gets a
  # placeholder that Anthropic would reject. It is not sk-ant- shaped, so the subscription guard has nothing to read in it.
  if [ "$PROFILE_NAME" = live ] && [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -z "$(file_value ANTHROPIC_API_KEY "$SFCT_AGENT_ENV_FILE")" ]; then
    export ANTHROPIC_API_KEY=unused-the-stand-in-host-spends-the-token-of-each-run
  fi
  export SFCT_HARNESS=agent_runner.harness.hc_dispatch:factory
  export SFCT_HC_MACHINE=dispatch-stand-in SFCT_HC_SSH_TARGET=lab@dispatch-host SFCT_HC_WORKSPACE=/home/lab/workspace
  export SFCT_HC_SSH_KEY="$SFCT_MOCK_DISPATCH_KEY" SFCT_DISPATCH_AUTHORIZED_KEYS="$SFCT_MOCK_DISPATCH_KEY.pub"
  # A writing session gets Bash for the repo's tests, as the runner's agent does. The stand-in has the bubblewrap that
  # keeps the run token from those commands; a shell value of 0 turns it off.
  export SFCT_HC_BASH="${SFCT_HC_BASH:-1}"
  # The stand-in's checkout of this repo, which each run's first job builds the workspace from. A bundle of HEAD, not a
  # mount: a worktree's .git points into another repository, which the container cannot read. Only committed work is in it.
  export SFCT_DISPATCH_BUNDLE="$SFCT_MOCK_DISPATCH_KEY.bundle"
  git -C "$ROOT" bundle create -q "$SFCT_DISPATCH_BUNDLE" HEAD || { echo "refusing: could not bundle HEAD of $ROOT for the stand-in" >&2; exit 1; }
  export SFCT_HC_WORKSPACE_SOURCE=/home/lab/agent-lab
  case "${SFCT_DISPATCH_CLAUDE:-fake}" in
    fake) export SFCT_DISPATCH_HOST_TARGET=dispatch-host ;;
    real) export SFCT_DISPATCH_HOST_TARGET=dispatch-host-real ;;
    *) echo "refusing: SFCT_DISPATCH_CLAUDE=$SFCT_DISPATCH_CLAUDE, it takes fake or real" >&2; exit 1 ;;
  esac
elif [ "${SFCT_DISPATCH_CLAUDE:-fake}" != fake ]; then
  echo "refusing: SFCT_DISPATCH_CLAUDE=$SFCT_DISPATCH_CLAUDE names the claude of the stand-in dispatch host, which only SFCT_MOCK_DISPATCH_KEY starts" >&2
  exit 1
fi

# One setting of the profile: the shell, then the profile's env file, then the agent .env.
profile_setting() {
  local value="${!1:-}"
  [ -n "$value" ] || value="$(file_value "$1" "$ROOT/stacks/ticket-agent/$PROFILE_NAME.env")"
  [ -n "$value" ] || value="$(file_value "$1" "$SFCT_AGENT_ENV_FILE")"
  printf '%s' "$value"
}

# Sets SFCT_LOCAL_UID and SFCT_LOCAL_GID to the container user that is this host user, for the services that write or
# read this user's files through a bind mount. Rootless Docker maps container uid 0 to this user and every other uid to
# a subordinate id, so there `id -u` names a stranger who cannot create the ticket file's temporary file or read a
# private acli login.
use_host_user() {
  export SFCT_LOCAL_UID SFCT_LOCAL_GID
  if docker info --format '{{json .SecurityOptions}}' 2>/dev/null | grep -q 'name=rootless'; then
    SFCT_LOCAL_UID=0 SFCT_LOCAL_GID=0
  else
    SFCT_LOCAL_UID="$(id -u)" SFCT_LOCAL_GID="$(id -g)"
  fi
}

# The JIRA tracker is served by jira-tracker on the ai-atm network, from acli, and only reads.
JIRA_TRACKER_URL="http://jira-tracker:8300"
SFCT_JIRA_TRACKER_PORT="${SFCT_JIRA_TRACKER_PORT:-8310}"
[ "$SFCT_TRACKER_BACKEND" != jira ] || PROFILES="$PROFILES,jira-tracker"

use_jira_tracker() {
  [ "$SFCT_TRACKER_BACKEND" = jira ] || return 0
  local config_name cache_name source
  if [ "$PROFILE_NAME" = live ] && [ -n "$(profile_setting SFCT_JIRA_DEMO_NO_LABEL)" ]; then
    echo "SFCT_JIRA_DEMO_NO_LABEL is refused in the live profile: it waives the opt-in label, and real runs always filter by label." >&2
    exit 1
  fi
  config_name="$(profile_setting SFCT_JIRA_CONFIG_FILE)"
  local config_dir
  config_dir="$(profile_setting SFCT_JIRA_CONFIG_DIR)"
  if [ "$PROFILE_NAME" = mock ] && [ -z "$config_name" ]; then
    # The mock JIRA has teams, sprints and statuses, and its scope file is the one the mock profile reads.
    config_name=jira-scope.yaml
    config_dir="${config_dir:-$ROOT/seeds}"
  fi
  [ -n "$(profile_setting SFCT_JIRA_BASE_JQL)" ] || [ -n "$config_name" ] || {
    echo "SFCT_TRACKER_BACKEND=jira needs SFCT_JIRA_BASE_JQL, the scope of every read (for example: project = STX AND \"Team\" = Backend), or a scope file named by SFCT_JIRA_CONFIG_FILE. Set it in stacks/ticket-agent/.env." >&2
    exit 1
  }
  local dir
  source="$(profile_setting SFCT_JIRA_SOURCE)"
  # The mock profile has a fake acli, and a replay asks JIRA nothing, so neither reads the login.
  if [ "$PROFILE_NAME" = mock ] || [ "$source" = cache ]; then
    dir="$ROOT/stacks/ticket-agent/data/acli-none"
    mkdir -p "$dir"
  else
    dir="${SFCT_ACLI_CONFIG_DIR:-$HOME/.config/acli}"
    [ -f "$dir/jira_config.yaml" ] || {
      echo "no acli login at $dir. Log in once on this machine with: acli jira auth login (python/jira_tracker/README.md)." >&2
      exit 1
    }
  fi
  # The scope file and the snapshot are named as a file in SFCT_JIRA_CONFIG_DIR, and the service sees them as /jira-config.
  config_dir="${config_dir:-$ROOT/stacks/ticket-agent/data/jira-none}"
  mkdir -p "$config_dir"
  [ -z "$config_name" ] || export SFCT_JIRA_CONFIG_FILE="/jira-config/$config_name"
  cache_name="$(profile_setting SFCT_JIRA_CACHE_FILE)"
  # A replay reads its snapshot from the read-only config directory. Otherwise the cache is written to a scratch directory.
  if [ -n "$cache_name" ]; then
    if [ "$source" = cache ]; then export SFCT_JIRA_CACHE_FILE="/jira-config/$cache_name"; else export SFCT_JIRA_CACHE_FILE="/jira-cache/$cache_name"; fi
  fi
  export SFCT_JIRA_CONFIG_DIR="$config_dir" SFCT_JIRA_SOURCE="$source"
  for name in SFCT_JIRA_DEMO_NO_LABEL SFCT_JIRA_SANDBOX_LABEL SFCT_JIRA_GROUP SFCT_JIRA_SPRINT SFCT_JIRA_CACHE_TTL_S SFCT_JIRA_LIST_LIMIT; do
    export "$name=$(profile_setting "$name")"
  done
  # The service runs as this user, because the login files are this user's and private to it.
  export SFCT_TRACKER_BASE_URL="$JIRA_TRACKER_URL" SFCT_ACLI_CONFIG_DIR="$dir" SFCT_JIRA_TRACKER_PORT
  use_host_user
}

use_local_backends() {
  if [ "$SFCT_TRACKER_BACKEND" = file ]; then
    local file="${SFCT_TRACKER_FILE:-$ROOT/stacks/ticket-agent/data/tickets/tickets.yaml}" sample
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
    export SFCT_TICKETS_DIR SFCT_TRACKER_FILE_NAME SFCT_TRACKER_BASE_URL
    SFCT_TICKETS_DIR="$(dirname "$file")" SFCT_TRACKER_FILE_NAME="$(basename "$file")" SFCT_TRACKER_BASE_URL="$LOCAL_BACKEND_URL"
  fi
  if [ "$SFCT_CODEHOST_BACKEND" = local ]; then
    # The runner clones and pushes to the repo by path, with no token, and mounts that repo alone.
    export SFCT_CODEHOST_BASE_URL="$LOCAL_BACKEND_URL" SFCT_GIT_CLONE_URL=/git/repo.git SFCT_RUNNER_GIT_MOUNT=local_repo:/git/repo.git SFCT_RUNNER_GIT_TOKEN=
  fi
  export SFCT_LOCAL_BACKEND_PORT
  use_host_user
}

agent_services() {
  # Naming the services turns on the profiles they need and leaves the others out.
  if [ "$PROFILE_NAME" = live ] && [ "${SFCT_OLLAMA:-local}" = host ]; then
    # The host-ollama profile, and the compose ollama left out.
    if [ "${SFCT_OLLAMA_RELAY:-}" = skip ]; then echo wrapper worker agent-runner; else echo wrapper worker agent-runner ollama-relay; fi
  elif [ "$PROFILE_NAME" = live ] && ! uses_compose_ollama; then
    echo wrapper worker agent-runner inference-gateway
  else
    return 0
  fi
  if [ "$SFCT_TRACKER_BACKEND" = file ] || [ "$SFCT_CODEHOST_BACKEND" = local ]; then echo local-backend; fi
  if [ "$SFCT_TRACKER_BACKEND" = jira ]; then echo jira-tracker; fi
}

active_runs() {
  # The wrapper counts the runs that are not finished from Temporal visibility, so it needs no worker.
  local key
  key="$(file_value SFCT_INTEGRATION_KEY "$SFCT_AGENT_ENV_FILE")"
  local n
  n="$(curl -fs -m 5 -H "X-Integration-Key: $key" "http://localhost:$SFCT_WRAPPER_PORT/runs/active" 2>/dev/null | jq -r '.active // 0' 2>/dev/null || true)"
  echo "${n:-0}"
}

# What the local code host's repo volume was seeded from, which the volume itself does not say. It has its own file because
# the volume outlives starts on other backends: only a start that runs the local code host says anything about it.
SEED_FILE="$STATE_FILE.seed"
remember() {
  printf 'profile=%s\ntracker=%s\ncodehost=%s\n' "$PROFILE_NAME" "$SFCT_TRACKER_BACKEND" "$SFCT_CODEHOST_BACKEND" >"$STATE_FILE"
  [ "$SFCT_CODEHOST_BACKEND" != local ] || printf '%s\n' "${SFCT_LOCAL_GIT_SEED:-}" >"$SEED_FILE"
}

# A fresh clone has no env files, and compose refuses to start without the secrets in them. Make them from the examples
# with fresh random keys, once, so `./scripts/stack.sh mock up` works with nothing set up by hand. Files that exist are
# never touched, and a file named by SFCT_N8N_ENV_FILE or SFCT_AGENT_ENV_FILE is the caller's to make.
make_env_files() {
  # One of them present means someone set it up: their keys stay, and a missing half is theirs to make.
  [ -f "$SFCT_N8N_ENV_FILE" ] || [ -f "$SFCT_AGENT_ENV_FILE" ] && return 0
  [ "$SFCT_N8N_ENV_FILE" = "$ROOT/stacks/n8n/.env" ] && [ "$SFCT_AGENT_ENV_FILE" = "$ROOT/stacks/ticket-agent/.env" ] || return 0
  command -v openssl >/dev/null || { echo "openssl is needed to make the env files" >&2; exit 1; }
  local key
  key="$(openssl rand -hex 24)"
  (
    umask 077
    cp "$ROOT/stacks/n8n/.env.example" "$SFCT_N8N_ENV_FILE"
    cp "$ROOT/stacks/ticket-agent/.env.example" "$SFCT_AGENT_ENV_FILE"
    sed -i "s/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=$key/; s/^N8N_ENCRYPTION_KEY=.*/N8N_ENCRYPTION_KEY=$(openssl rand -hex 32)/; s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$(openssl rand -hex 16)/; s/^POSTGRES_NON_ROOT_PASSWORD=.*/POSTGRES_NON_ROOT_PASSWORD=$(openssl rand -hex 16)/" "$SFCT_N8N_ENV_FILE"
    sed -i "s/^SFCT_INTEGRATION_KEY=.*/SFCT_INTEGRATION_KEY=$key/; s/^SFCT_REDEEM_KEY=.*/SFCT_REDEEM_KEY=$(openssl rand -hex 24)/" "$SFCT_AGENT_ENV_FILE"
  )
  echo "made $SFCT_N8N_ENV_FILE and $SFCT_AGENT_ENV_FILE with fresh random keys"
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
    # An isolated copy's network is its own only under the name `up` gives it, not under an SFCT_NETWORK the caller chose.
    isolated=no
    [ -z "$SUFFIX" ] || [ "$SFCT_NETWORK" != "ai-atm$SUFFIX" ] || isolated=yes
    stack_network_remove_if_unused "$SFCT_NETWORK" "$isolated"
    ;;

  up)
    make_env_files
    refuse_subscription
    # Compose creates a missing bind-mount source as root, so the default mirror directory is made here, as this user,
    # before any compose call. Otherwise data/ is root-owned and the file tracker cannot make data/tickets.
    mkdir -p "$ROOT/stacks/ticket-agent/data/mirrors"
    use_local_backends
    use_jira_tracker
    stack_network_create "$SFCT_NETWORK"
    [ -z "$SUFFIX" ] || stack_checkout_record "$SUFFIX" "$ROOT"
    want="profile=$PROFILE_NAME
tracker=$SFCT_TRACKER_BACKEND
codehost=$SFCT_CODEHOST_BACKEND"
    if [ -f "$STATE_FILE" ] && [ "$(cat "$STATE_FILE")" != "$want" ]; then
      echo "profile or backend changed since the last start: Temporal history will be reset"
      if [ "$FORCE" != true ] && [ "$(active_runs)" -gt 0 ]; then
        echo "refusing: $(active_runs) run(s) are still going. Finish them, or pass --force." >&2
        exit 1
      fi
      compose ticket-agent "$AGENT_PROJECT" --profile '*' down --remove-orphans
      compose temporal "$TEMPORAL_PROJECT" down --remove-orphans -v
    fi

    # A local code host repo is seeded once, when its volume is new, so a changed seed needs new volumes: the next run on the
    # sample package would otherwise find this checkout's files, or the reverse. Only those two volumes go; Temporal keeps its history.
    if [ "$SFCT_CODEHOST_BACKEND" = local ] && [ "$(cat "$SEED_FILE" 2>/dev/null || true)" != "${SFCT_LOCAL_GIT_SEED:-}" ]; then
      echo "the local code host's seed changed (to '${SFCT_LOCAL_GIT_SEED:-the sample package}'): recreating its repo volumes"
      if [ "$FORCE" != true ] && [ "$(active_runs)" -gt 0 ]; then
        echo "refusing: $(active_runs) run(s) are still going. Finish them, or pass --force." >&2
        exit 1
      fi
      compose ticket-agent "$AGENT_PROJECT" --profile '*' down --remove-orphans
      docker volume rm "${AGENT_PROJECT}_local_repo" "${AGENT_PROJECT}_local_mrs" >/dev/null 2>&1 || true
    fi

    compose temporal "$TEMPORAL_PROJECT" up -d --wait
    if [ -n "$SUFFIX" ]; then
      SFCT_TRAEFIK_ENABLE=false compose n8n "$N8N_PROJECT" up -d --wait postgres n8n
    else
      compose n8n "$N8N_PROJECT" up -d --wait
    fi
    # shellcheck disable=SC2046
    COMPOSE_PROFILES="$PROFILES" compose ticket-agent "$AGENT_PROJECT" up -d --build $(agent_services)
    remember
    if [ "$SFCT_TRACKER_BACKEND" = file ] || [ "$SFCT_CODEHOST_BACKEND" = local ]; then
      for _ in $(seq 1 90); do curl -fs -m 2 "http://localhost:$SFCT_LOCAL_BACKEND_PORT/healthz" >/dev/null 2>&1 && break; sleep 1; done
    fi
    if [ "$SFCT_TRACKER_BACKEND" = jira ]; then
      for _ in $(seq 1 90); do curl -fs -m 2 "http://localhost:$SFCT_JIRA_TRACKER_PORT/healthz" >/dev/null 2>&1 && break; sleep 1; done
    fi

    # What the deploy script sees. Mock gets the profile's dummies, so a real token never reaches its
    # n8n credentials. Live gets the real ones from the gitignored env files (SFCT_GIT_TOKEN, which the deploy script maps to the code host tool variable).
    export SFCT_INTEGRATION_KEY="${SFCT_INTEGRATION_KEY:-$(file_value SFCT_INTEGRATION_KEY "$SFCT_N8N_ENV_FILE")}"
    if [ "$PROFILE_NAME" = mock ]; then
      export SFCT_GIT_TOKEN
      SFCT_GIT_TOKEN="$(file_value SFCT_GIT_TOKEN "$ROOT/stacks/n8n/mock.env")"
    else
      export SFCT_GIT_TOKEN
      SFCT_GIT_TOKEN="${SFCT_GIT_TOKEN:-$(file_value SFCT_GIT_TOKEN "$SFCT_AGENT_ENV_FILE")}"
    fi
    export SFCT_N8N_URL="${SFCT_N8N_URL:-http://localhost:${SFCT_N8N_HOST_PORT:-5678}}"
    # An isolated copy has an n8n of its own, which the API key of the main one does not open. It gets its own
    # owner and key the first time, kept in a gitignored file so the next `up` finds it again.
    if [ -n "$SUFFIX" ] && [ -z "${N8N_API_KEY:-}" ]; then
      KEY_FILE="$ROOT/stacks/.n8n-api-key$SUFFIX"
      [ -s "$KEY_FILE" ] || { (umask 077; SFCT_N8N_MCP_TOKEN_FILE="$ROOT/stacks/.n8n-mcp-token$SUFFIX" "$ROOT/scripts/bootstrap-n8n-owner.sh" >"$KEY_FILE"); echo "created the n8n owner, API key and instance MCP token of this copy ($KEY_FILE)"; }
      export N8N_API_KEY
      N8N_API_KEY="$(cat "$KEY_FILE")"
    fi
    # n8n has no healthcheck of its own: a recreated container is "running" well before its public API
    # answers, and /healthz comes up earlier still, so wait for the API.
    if [ -n "${N8N_API_KEY:-}" ]; then
      for _ in $(seq 1 120); do
        curl -fs -m 3 -H "X-N8N-API-KEY: $N8N_API_KEY" "$SFCT_N8N_URL/api/v1/workflows?limit=1" >/dev/null 2>&1 && break
        sleep 1
      done
    else
      for _ in $(seq 1 90); do curl -fs -m 2 "$SFCT_N8N_URL/healthz" >/dev/null 2>&1 && break; sleep 1; done
    fi
    SFCT_N8N_MCP_EXPOSE="${SFCT_N8N_MCP_EXPOSE:-$([ -n "$SUFFIX" ] && [ "$PROFILE_NAME" = mock ] && echo 1)}" "$ROOT/scripts/deploy-workflows.sh"
    echo "$PROFILE_NAME stack is up (tracker: $SFCT_TRACKER_BACKEND, codehost: $SFCT_CODEHOST_BACKEND)"
    ;;
esac
