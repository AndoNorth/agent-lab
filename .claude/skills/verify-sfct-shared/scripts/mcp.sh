#!/usr/bin/env bash
# List the tools of, or call one tool on, one of the isolated copy's n8n MCP servers. Read-only unless the tool writes.
# Usage: mcp.sh <instance|community> list
#        mcp.sh <instance|community> call <tool> ['<json arguments>']
#   instance    n8n's built-in server on the copy's n8n: search_workflows, get_workflow_details, execute_workflow
#   community   czlonkowski/n8n-mcp through npx, against the copy's REST API (needs network for the first npx fetch)
# Keys are read from the copy's files under stacks/ and never printed. A session that does not load .mcp.json can reach the servers this
# is how they reach the servers.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"
export SFCT_N8N_KEY_FILE="$(verify_n8n_key_file)" SFCT_N8N_MCP_TOKEN_FILE="$(verify_n8n_mcp_token_file)"
exec uv run --quiet "$SFCT_VERIFY_SKILL_DIR/scripts/mcp.py" "$@"
