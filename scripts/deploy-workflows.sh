#!/usr/bin/env bash
# deploy-workflows.sh
#
# Upserts every workflows/*.json into n8n through the REST API and activates it.
# An existing workflow (matched by name) is deactivated, updated, then reactivated,
# so an active workflow is never edited in place.
#
# Order is lib-*, int-*, api-*, so shared sub-workflows exist before their callers.
# Placeholders in the JSON are resolved at deploy time:
#   __CRED_INTEGRATION_KEY__   id of the "Integration Key" Header Auth credential
#   __WF:<name>__              id of the deployed workflow with that name
#
# The credential is created once, from INTEGRATION_KEY, and found again through the
# workflows that reference it. To rotate the key, delete the credential AND the
# workflows that reference it (or change the credential in the n8n editor), then run
# this script again.
#
# Usage:
#   ./scripts/deploy-workflows.sh

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
: "${INTEGRATION_KEY:?INTEGRATION_KEY not found. Set it in the environment or in stacks/n8n/.env}"

CRED_NAME="Integration Key"
WORKFLOWS_DIR="$REPO_ROOT/workflows"

workflow_id_by_name() {
  api "$N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$1" '[.data[]? | select(.name == $n) | .id][0] // empty'
}

ensure_credential() {
  local id
  id="$(api "$N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$CRED_NAME" '[.data[]?.nodes[]? | .credentials.httpHeaderAuth? | select(.name == $n) | .id][0] // empty')"
  if [ -z "$id" ]; then
    id="$(api -X POST "$N8N_URL/api/v1/credentials" -d "$(jq -n --arg n "$CRED_NAME" --arg v "$INTEGRATION_KEY" \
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
  body="$(resolve_placeholders "$file" | jq -c '{name, nodes, connections, settings}')"
  id="$(workflow_id_by_name "$name")"
  if [ -n "$id" ]; then
    api -X POST "$N8N_URL/api/v1/workflows/$id/deactivate" >/dev/null
    res="$(api -X PUT "$N8N_URL/api/v1/workflows/$id" -d "$body")"
  else
    res="$(api -X POST "$N8N_URL/api/v1/workflows" -d "$body")"
  fi
  id="$(jq -r '.id // empty' <<<"$res")"
  [ -n "$id" ] || { echo "  FAILED $name: $res" >&2; exit 1; }
  if [ "$(api -X POST "$N8N_URL/api/v1/workflows/$id/activate" | jq -r '.active')" != "true" ]; then
    echo "  FAILED to activate $name ($id)" >&2
    exit 1
  fi
  echo "  deployed $name ($id)"
}

CRED_ID="$(ensure_credential)"
echo "Deploying workflows to $N8N_URL"
for prefix in lib int api; do
  for file in "$WORKFLOWS_DIR/$prefix"-*.json; do
    [ -f "$file" ] && deploy_one "$file"
  done
done
echo "Done."
