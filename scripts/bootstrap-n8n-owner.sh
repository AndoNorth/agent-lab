#!/usr/bin/env bash
# bootstrap-n8n-owner.sh
#
# Turns a fresh n8n (no owner yet) into one the deploy and check scripts can drive: creates the owner,
# logs in and mints an API key with every scope. Prints the key on stdout, so the caller decides where
# it goes. While it holds the owner's session it also turns on instance-level MCP, which only the owner
# can do, and, when SFCT_N8N_MCP_TOKEN_FILE names a file, saves the MCP token there (mode 0600). CI uses it because nobody can click through the setup wizard there; on a dev machine you do
# that once in the UI (see docs/guides/dev-env-setup.md), so this is only for a throwaway stack.
#
# Usage:
#   N8N_API_KEY="$(./scripts/bootstrap-n8n-owner.sh)"
#   SFCT_N8N_URL=http://localhost:15678 ./scripts/bootstrap-n8n-owner.sh
#   SFCT_N8N_MCP_TOKEN_FILE=stacks/.n8n-mcp-token-x ./scripts/bootstrap-n8n-owner.sh

set -euo pipefail
SFCT_N8N_URL="${SFCT_N8N_URL:-http://localhost}"
EMAIL="ci@example.com"
PASSWORD="$(openssl rand -hex 16)Aa1"  # a throwaway stack, the password is never needed again
jar="$(mktemp)"; trap 'rm -f "$jar"' EXIT
post() { curl -fsS -b "$jar" -c "$jar" -X POST -H 'Content-Type: application/json' "$SFCT_N8N_URL/rest/$1" -d "$2"; }

# The container is healthy before its REST routes are registered: until then the editor answers 200 with html.
ready=false
for _ in $(seq 1 120); do
  curl -fs -m 3 "$SFCT_N8N_URL/rest/settings" 2>/dev/null | jq -e '.data.userManagement' >/dev/null 2>&1 && { ready=true; break; }
  sleep 1
done
$ready || { echo "n8n at $SFCT_N8N_URL did not serve its REST API" >&2; exit 1; }
post owner/setup "{\"email\":\"$EMAIL\",\"firstName\":\"CI\",\"lastName\":\"Bot\",\"password\":\"$PASSWORD\"}" >/dev/null
post login "{\"emailOrLdapLoginId\":\"$EMAIL\",\"password\":\"$PASSWORD\"}" >/dev/null
scopes="$(curl -fsS -b "$jar" "$SFCT_N8N_URL/rest/api-keys/scopes" | jq -c .data)"
api_key="$(post api-keys "{\"label\":\"ci\",\"scopes\":$scopes,\"expiresAt\":null}" | jq -r .data.rawApiKey)"

# Instance-level MCP is off on a fresh n8n and the setting is owner-only, so this is the only chance to turn it on.
curl -fsS -b "$jar" -X PATCH -H 'Content-Type: application/json' "$SFCT_N8N_URL/rest/mcp/settings" -d '{"mcpAccessEnabled":true}' >/dev/null
if [ -n "${SFCT_N8N_MCP_TOKEN_FILE:-}" ]; then
  mcp_token="$(curl -fsS -b "$jar" "$SFCT_N8N_URL/rest/mcp/api-key" | jq -r '.data.apiKey // empty')"
  [ -n "$mcp_token" ] || { echo "n8n did not return an MCP token" >&2; exit 1; }
  (umask 077; printf '%s\n' "$mcp_token" >"$SFCT_N8N_MCP_TOKEN_FILE")
fi
printf '%s\n' "$api_key"
