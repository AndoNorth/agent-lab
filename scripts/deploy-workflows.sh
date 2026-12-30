#!/usr/bin/env bash
# deploy-workflows.sh
#
# Upserts the workflows into n8n through the REST API and activates them.
# An existing workflow (matched by name) is deactivated, updated, then reactivated,
# so an active workflow is never edited in place.
#
# What is deployed:
#   workflows/lib-*.json, int-llm-plan and api-*.json            always
#   workflows/backends/$SFCT_TRACKER_BACKEND/int-tracker-*.json       the tracker port's backend
#   workflows/backends/$SFCT_CODEHOST_BACKEND/int-codehost-*.json     the code host port's backend
# Both backends default to github. A value with no folder (file, local, or a custom one served by
# another service) deploys nothing for that port. Every int-* workflow in n8n that is not in the
# selected set is deleted, so switching backend leaves no stale webhook behind.
#
# Order is lib-*, int-*, api-*, so shared sub-workflows exist before their callers.
# Placeholders in the JSON are resolved at deploy time:
#   __CRED_INTEGRATION_KEY__   id of the "Integration Key" Header Auth credential
#   __CRED_GITHUB_TOKEN__      id of the "GitHub Token" Header Auth credential
#   __CRED_GITLAB_TOKEN__      id of the "GitLab Token" Header Auth credential (PRIVATE-TOKEN)
#   __WF:<name>__              id of the deployed workflow with that name
#
# The Integration Key credential is created once, from SFCT_INTEGRATION_KEY, and found again through
# the workflows that reference it. To rotate the key, delete the credential AND the workflows that
# reference it (or change the credential in the n8n editor), then run this script again.
# The GitHub Token credential is rewritten on every run from GITHUB_TOKEN, and the GitLab Token one from GITLAB_TOKEN,
# which export_git_tool_token (scripts/lib/env-names.sh) fills from SFCT_GIT_TOKEN, because the token differs per
# profile and a switch must not leave a stale one behind. Each is written only when its backend is selected.
#
# SFCT_N8N_MCP_EXPOSE=1 also sets availableInMCP on every deployed workflow, so the instance MCP server's
# search_workflows finds them and execute_workflow can run them. stack.sh sets it for an isolated mock copy only (a live copy holds a real token):
# execute_workflow runs a workflow with its real side effects, which a throwaway mock stack can take and a
# developer's own stack should opt into per workflow in the editor.
#
# Usage:
#   ./scripts/deploy-workflows.sh
#   SFCT_TRACKER_BACKEND=jira SFCT_CODEHOST_BACKEND=github ./scripts/deploy-workflows.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${SFCT_INTEGRATION_KEY:?SFCT_INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"

SFCT_TRACKER_BACKEND="${SFCT_TRACKER_BACKEND:-github}"
SFCT_CODEHOST_BACKEND="${SFCT_CODEHOST_BACKEND:-github}"
CRED_NAME="Integration Key"
GITHUB_CRED_NAME="GitHub Token"
GITLAB_CRED_NAME="GitLab Token"
WORKFLOWS_DIR="$REPO_ROOT/workflows"
USES_GITHUB=false
[ "$SFCT_TRACKER_BACKEND" = github ] || [ "$SFCT_CODEHOST_BACKEND" = github ] && USES_GITHUB=true
USES_GITLAB=false
[ "$SFCT_CODEHOST_BACKEND" = gitlab ] && USES_GITLAB=true

workflow_id_by_name() {
  api "$SFCT_N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$1" '[.data[]? | select(.name == $n) | .id][0] // empty'
}

ensure_credential() {
  local id
  id="$(api "$SFCT_N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$CRED_NAME" '[.data[]?.nodes[]? | .credentials.httpHeaderAuth? | select(.name == $n) | .id][0] // empty')"
  if [ -z "$id" ]; then
    id="$(api -X POST "$SFCT_N8N_URL/api/v1/credentials" -d "$(jq -n --arg n "$CRED_NAME" --arg v "$SFCT_INTEGRATION_KEY" \
      '{name: $n, type: "httpHeaderAuth", data: {name: "X-Integration-Key", value: $v}}')" | jq -r '.id // empty')"
    [ -n "$id" ] || { echo "could not create the $CRED_NAME credential" >&2; exit 1; }
    echo "  created credential \"$CRED_NAME\" ($id)" >&2
  fi
  echo "$id"
}

resolve_placeholders() {
  local text wf wid
  text="$(cat "$1")"
  text="${text//__CRED_INTEGRATION_KEY__/$CRED_ID}"
  text="${text//__CRED_GITHUB_TOKEN__/${GITHUB_CRED_ID:-}}"
  text="${text//__CRED_GITLAB_TOKEN__/${GITLAB_CRED_ID:-}}"
  while [[ $text =~ __WF:([a-z0-9-]+)__ ]]; do
    wf="${BASH_REMATCH[1]}"
    wid="$(workflow_id_by_name "$wf")"
    [ -n "$wid" ] || { echo "workflow $wf must be deployed before $1" >&2; exit 1; }
    text="${text//__WF:${wf}__/$wid}"
  done
  printf '%s' "$text"
}

deploy_one() {
  local file="$1" name body id res
  name="$(jq -r '.name' "$file")"
  body="$(resolve_placeholders "$file" | jq -c --arg mcp "${SFCT_N8N_MCP_EXPOSE:-}" \
    '{name, nodes, connections, settings} | if $mcp == "1" then .settings.availableInMCP = true else . end')"
  id="$(workflow_id_by_name "$name")"
  if [ -n "$id" ]; then
    api -X POST "$SFCT_N8N_URL/api/v1/workflows/$id/deactivate" >/dev/null
    res="$(api -X PUT "$SFCT_N8N_URL/api/v1/workflows/$id" -d "$body")"
  else
    res="$(api -X POST "$SFCT_N8N_URL/api/v1/workflows" -d "$body")"
  fi
  id="$(jq -r '.id // empty' <<<"$res")"
  [ -n "$id" ] || { echo "  FAILED $name: $res" >&2; exit 1; }
  if [ "$(api -X POST "$SFCT_N8N_URL/api/v1/workflows/$id/activate" | jq -r '.active')" != "true" ]; then
    echo "  FAILED to activate $name ($id)" >&2
    exit 1
  fi
  echo "  deployed $name ($id)"
}

# The deploy files for this run, in order. Each line is a path.
selected_files() {
  local f
  for f in "$WORKFLOWS_DIR"/lib-*.json; do
    case "$(basename "$f")" in
      lib-github-request.json) $USES_GITHUB && echo "$f" ;;
      lib-gitlab-request.json) $USES_GITLAB && echo "$f" ;;
      *) echo "$f" ;;
    esac
  done
  for f in "$WORKFLOWS_DIR/backends/$SFCT_TRACKER_BACKEND"/int-tracker-*.json \
           "$WORKFLOWS_DIR/backends/$SFCT_CODEHOST_BACKEND"/int-codehost-*.json \
           "$WORKFLOWS_DIR"/int-*.json; do
    [ -f "$f" ] && echo "$f"
  done
  for f in "$WORKFLOWS_DIR"/api-*.json; do
    echo "$f"
  done
}

delete_unselected_int() {
  local keep="$1" id name
  while IFS=$'\t' read -r id name; do
    [ -n "$id" ] || continue
    if ! grep -qxF "$name" <<<"$keep"; then
      api -X POST "$SFCT_N8N_URL/api/v1/workflows/$id/deactivate" >/dev/null
      api -X DELETE "$SFCT_N8N_URL/api/v1/workflows/$id" >/dev/null
      echo "  removed $name ($id), not part of the selected backends"
    fi
  done < <(api "$SFCT_N8N_URL/api/v1/workflows?limit=250" | jq -r '.data[]? | select(.name | startswith("int-")) | [.id, .name] | @tsv')
}

# ensure_token_credential NAME TOKEN HEADER VALUE_PREFIX: the credential is replaced on every run, with the id on stdout.
ensure_token_credential() {
  local cred="$1" token="$2" header="$3" prefix="$4" id res
  [ -n "$token" ] || { echo "SFCT_GIT_TOKEN is not set, and the backend that needs the $cred credential is selected" >&2; exit 1; }
  id="$(api "$SFCT_N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$cred" '[.data[]?.nodes[]? | .credentials.httpHeaderAuth? | select(.name == $n) | .id][0] // empty')"
  if [ -n "$id" ]; then
    # The public API cannot update a credential, so it is replaced. The workflows that used the old
    # one are redeployed below with the new id.
    api -X DELETE "$SFCT_N8N_URL/api/v1/credentials/$id" >/dev/null || true
  fi
  res="$(api -X POST "$SFCT_N8N_URL/api/v1/credentials" -d "$(jq -n --arg n "$cred" --arg h "$header" --arg v "$prefix$token" \
    '{name: $n, type: "httpHeaderAuth", data: {name: $h, value: $v}}')")"
  id="$(jq -r '.id // empty' <<<"$res")"
  [ -n "$id" ] || { echo "could not create the $cred credential" >&2; exit 1; }
  echo "  wrote credential \"$cred\" ($id)" >&2
  echo "$id"
}

export_git_tool_token
CRED_ID="$(ensure_credential)"
GITHUB_CRED_ID=""
GITLAB_CRED_ID=""
$USES_GITHUB && GITHUB_CRED_ID="$(ensure_token_credential "$GITHUB_CRED_NAME" "${GITHUB_TOKEN:-}" Authorization "Bearer ")"
$USES_GITLAB && GITLAB_CRED_ID="$(ensure_token_credential "$GITLAB_CRED_NAME" "${GITLAB_TOKEN:-}" PRIVATE-TOKEN "")"
echo "Deploying workflows to $SFCT_N8N_URL (tracker: $SFCT_TRACKER_BACKEND, codehost: $SFCT_CODEHOST_BACKEND)"
FILES="$(selected_files)"
delete_unselected_int "$(while IFS= read -r f; do jq -r '.name' "$f"; done <<<"$FILES" | grep '^int-' || true)"
while IFS= read -r file; do
  [ -f "$file" ] && deploy_one "$file"
done <<<"$FILES"
echo "Done."
