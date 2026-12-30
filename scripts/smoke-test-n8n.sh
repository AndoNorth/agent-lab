#!/usr/bin/env bash
# smoke-test-n8n.sh
#
# Creates a throwaway webhook workflow in n8n through the REST API, calls it, and
# removes it. It proves the pieces an agent needs: the API key works, a workflow can
# be built and activated, webhooks answer through Traefik, nodes can read $env, and
# the X-Integration-Key check rejects a missing or wrong key.
#
# With --keep the workflow stays, so an agent can then test the n8n MCP tools
# (search_workflows, get_workflow_details, execute_workflow) against it.
#
# Usage:
#   ./scripts/smoke-test-n8n.sh          # create, test, delete
#   ./scripts/smoke-test-n8n.sh --keep   # create, test, leave it for the MCP check
#   ./scripts/smoke-test-n8n.sh --clean  # delete leftovers only
#
# Config (environment variable first, then the files below):
#   SFCT_N8N_URL          default http://localhost
#   N8N_API_KEY      env, or the "env" block of .claude/settings.local.json
#   SFCT_INTEGRATION_KEY  env, or stacks/n8n/.env (optional: key checks are skipped without it)
#   SFCT_WRAPPER_PORT     the wrapper port of an isolated copy, default 8100 (SFCT_WRAPPER_DIRECT_URL overrides)
#
# Requirements: curl, jq, and the n8n stack running.

set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"
n8n_load_config
NAME="n8n-smoke-test (temporary)"
HOOK_PATH="smoke-test"
MODE="${1:-}"

FAILS=0
pass() { echo "  PASS  $1"; }
fail() { echo "  FAIL  $1"; FAILS=$((FAILS + 1)); }
warn() { echo "  WARN  $1"; }

delete_by_name() {
  api "$SFCT_N8N_URL/api/v1/workflows?limit=250" \
    | jq -r --arg n "$NAME" '.data[]? | select(.name == $n) | .id' \
    | while read -r id; do
        api -X POST "$SFCT_N8N_URL/api/v1/workflows/$id/deactivate" >/dev/null
        api -X DELETE "$SFCT_N8N_URL/api/v1/workflows/$id" >/dev/null
        echo "  removed workflow $id"
      done
}

if [ "$MODE" = "--clean" ]; then
  delete_by_name
  exit 0
fi

echo "n8n smoke test against $SFCT_N8N_URL"

code="$(curl -s -o /dev/null -w '%{http_code}' -H "X-N8N-API-KEY: $N8N_API_KEY" "$SFCT_N8N_URL/api/v1/workflows?limit=1")"
if [ "$code" = "200" ]; then pass "REST API accepts the API key"; else fail "REST API returned $code (wrong key, or n8n is not up)"; exit 1; fi

delete_by_name

WORKFLOW="$(jq -n --arg name "$NAME" --arg path "$HOOK_PATH" '{
  name: $name,
  nodes: [
    { id: "n1", name: "Webhook", type: "n8n-nodes-base.webhook", typeVersion: 2, position: [0, 0], webhookId: "n8n-smoke-test-hook",
      parameters: { httpMethod: "POST", path: $path, responseMode: "responseNode", options: {} } },
    { id: "n2", name: "Check key and env", type: "n8n-nodes-base.code", typeVersion: 2, position: [220, 0],
      parameters: { jsCode: "const j = $input.first().json;\nconst h = j.headers || {};\nconst key = $env.SFCT_INTEGRATION_KEY || \"\";\nconst keyOk = key.length > 0 && h[\"x-integration-key\"] === key;\nreturn [{ json: { keyOk, mockJiraUrl: $env.SFCT_MOCK_JIRA_URL, mockAdminUrl: $env.SFCT_MOCK_ADMIN_URL, body: j.body } }];" } },
    { id: "n3", name: "Key ok?", type: "n8n-nodes-base.if", typeVersion: 2.2, position: [440, 0],
      parameters: { conditions: { options: { caseSensitive: true, leftValue: "", typeValidation: "strict", version: 2 },
        conditions: [{ id: "c1", leftValue: "={{ $json.keyOk }}", rightValue: true,
          operator: { type: "boolean", operation: "true", singleValue: true } }], combinator: "and" }, options: {} } },
    { id: "n4", name: "Respond 200", type: "n8n-nodes-base.respondToWebhook", typeVersion: 1.1, position: [660, -80],
      parameters: { respondWith: "json", responseBody: "={{ { ok: true, env: { mock_jira_url: $json.mockJiraUrl, mock_admin_url: $json.mockAdminUrl }, echo: $json.body } }}", options: { responseCode: 200 } } },
    { id: "n5", name: "Respond 401", type: "n8n-nodes-base.respondToWebhook", typeVersion: 1.1, position: [660, 100],
      parameters: { respondWith: "json", responseBody: "={{ { error: { status: 401, retryable: false, message: \"missing or invalid X-Integration-Key\" } } }}", options: { responseCode: 401 } } }
  ],
  connections: {
    "Webhook": { main: [[{ node: "Check key and env", type: "main", index: 0 }]] },
    "Check key and env": { main: [[{ node: "Key ok?", type: "main", index: 0 }]] },
    "Key ok?": { main: [[{ node: "Respond 200", type: "main", index: 0 }], [{ node: "Respond 401", type: "main", index: 0 }]] }
  },
  settings: { executionOrder: "v1", availableInMCP: true }
}')"

ID="$(api -X POST "$SFCT_N8N_URL/api/v1/workflows" -d "$WORKFLOW" | jq -r '.id // empty')"
if [ -n "$ID" ]; then pass "workflow created (id $ID)"; else fail "workflow creation failed"; exit 1; fi

cleanup() { restore_llm_mode; [ "$MODE" = "--keep" ] || delete_by_name; }
trap cleanup EXIT

if [ "$(api -X POST "$SFCT_N8N_URL/api/v1/workflows/$ID/activate" | jq -r '.active')" = "true" ]; then
  pass "workflow activated"
else
  fail "workflow activation failed"; exit 1
fi
sleep 2

HOOK="$SFCT_N8N_URL/webhook/$HOOK_PATH"

if [ -n "$SFCT_INTEGRATION_KEY" ]; then
  out="$(curl -s -w '\n%{http_code}' -X POST "$HOOK" -H "X-Integration-Key: $SFCT_INTEGRATION_KEY" -H 'Content-Type: application/json' -d '{"hello":"world"}')"
  status="${out##*$'\n'}"; body="${out%$'\n'*}"
  if [ "$status" = "200" ] && [ "$(jq -r '.echo.hello' <<<"$body")" = "world" ]; then
    pass "webhook with the right key returns 200 and echoes the body"
  else
    fail "webhook with the right key returned $status: $body"
  fi
  if [ -n "$(jq -r '.env.mock_jira_url // empty' <<<"$body")" ]; then
    pass "nodes can read \$env (SFCT_MOCK_JIRA_URL = $(jq -r '.env.mock_jira_url' <<<"$body"))"
  else
    fail "\$env.SFCT_MOCK_JIRA_URL is empty: check N8N_BLOCK_ENV_ACCESS_IN_NODE=false and recreate n8n"
  fi
  if [ -z "$(jq -r '.env.mock_admin_url // empty' <<<"$body")" ]; then
    warn "\$env.SFCT_MOCK_ADMIN_URL is empty: recreate n8n from the current stacks/n8n/compose.yaml"
  fi
  s="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$HOOK" -H "X-Integration-Key: wrong" -H 'Content-Type: application/json' -d '{}')"
  if [ "$s" = "401" ]; then pass "a wrong key is rejected with 401"; else fail "a wrong key returned $s, expected 401"; fi
else
  warn "SFCT_INTEGRATION_KEY not found: skipping the key and \$env checks"
fi

s="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$HOOK" -H 'Content-Type: application/json' -d '{}')"
if [ "$s" = "401" ]; then pass "a missing key is rejected with 401"; else fail "a missing key returned $s, expected 401"; fi

# The run-action webhook needs the ticket-agent stack and the deployed workflows, so it is skipped without them.
echo "run-action webhook"
SFCT_WRAPPER_DIRECT_URL="${SFCT_WRAPPER_DIRECT_URL:-http://localhost:${SFCT_WRAPPER_PORT:-8100}}"
act() { curl -s -w '\n%{http_code}' -X POST "$SFCT_N8N_URL/webhook/run-action" -H 'Content-Type: application/json' -d "$1"; }
probe="$(act '{"run_id":"run-NOPE-1-aaaaaaaa","action":"approve_plan"}')"
if [ "$(jq -r '.error // empty' <<<"${probe%$'\n'*}" 2>/dev/null)" != "not_found" ]; then
  warn "api-run-action is not deployed or the wrapper is down (run ./scripts/deploy-workflows.sh): skipping"
elif [ -z "$SFCT_INTEGRATION_KEY" ]; then
  warn "SFCT_INTEGRATION_KEY not found: skipping the run-action checks"
else
  llm_mode_fixed
  # HOOK-102 is the seeded small ticket; the github mock serves it as issue 2, the other trackers by its key.
  tracker="$(curl -s "$SFCT_N8N_URL/webhook/profile" | jq -r '.tracker // empty')"
  case "$tracker" in file|jira) TICKET=HOOK-102 ;; *) TICKET=2 ;; esac
  RUN_ID="$(curl -s -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' -d "{\"ticket_id\":\"$TICKET\",\"budget_preset\":\"100k\"}" | jq -r '.run_id // empty')"
  state_of() { curl -s "$SFCT_N8N_URL/webhook/run?id=$RUN_ID" | jq -r '.state // empty'; }
  wait_state() { for _ in $(seq 1 60); do [ "$(state_of)" = "$1" ] && return 0; sleep 1; done; return 1; }
  if wait_state AWAITING_PLAN_APPROVAL; then pass "a run reached the plan gate ($RUN_ID)"; else fail "the run never reached the plan gate"; fi
  out="$(act "{\"run_id\":\"$RUN_ID\",\"action\":\"approve_mr\"}")"
  if [ "${out##*$'\n'}" = "409" ] && [ "$(jq -r '.error' <<<"${out%$'\n'*}")" = "invalid_state" ]; then
    pass "an action for another state is a 409 invalid_state"
  else
    fail "approve_mr at the plan gate returned: $out"
  fi
  if [ "$(state_of)" = "AWAITING_PLAN_APPROVAL" ]; then pass "the rejected action left the run waiting"; else fail "the rejected action changed the run"; fi
  out="$(act "{\"run_id\":\"$RUN_ID\",\"action\":\"approve_plan\"}")"
  if [ "${out##*$'\n'}" = "202" ]; then pass "a valid action is accepted with 202"; else fail "approve_plan returned: $out"; fi
  for key_header in "X-Integration-Key:" "X-Integration-Key;" "X-Integration-Key: wrong"; do
    s="$(curl -s -o /dev/null -w '%{http_code}' -X POST "$SFCT_WRAPPER_DIRECT_URL/runs/$RUN_ID/actions/approve_mr" -H "$key_header")"
    if [ "$s" = "403" ]; then pass "the wrapper rejects an action with a missing, empty or wrong key ($key_header)"; else fail "the wrapper answered $s for \"$key_header\""; fi
  done
  # Finish the run so the smoke test leaves no run waiting at a gate.
  if wait_state AWAITING_MR_REVIEW; then act "{\"run_id\":\"$RUN_ID\",\"action\":\"approve_mr\"}" >/dev/null; fi
  if wait_state COMPLETED; then pass "the run finished after the second approval"; else fail "the run did not complete"; fi
fi

echo
if [ "$MODE" = "--keep" ]; then
  echo "Workflow kept: \"$NAME\" (id $ID). Now ask your agent to call search_workflows and"
  echo "execute_workflow on it, then run ./scripts/smoke-test-n8n.sh --clean to remove it."
fi
if [ "$FAILS" -eq 0 ]; then echo "All checks passed."; else echo "$FAILS check(s) failed."; exit 1; fi
