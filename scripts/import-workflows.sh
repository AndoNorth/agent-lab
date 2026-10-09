#!/usr/bin/env bash
# import-workflows.sh
#
# Imports all workflow JSON files from the workflows/ directory into n8n.
# Use this to restore workflows after a fresh stack deployment, or to
# share workflows with a colleague who has cloned this repo.
#
# Usage:
#   ./scripts/import-workflows.sh
#
# Requirements:
#   - Docker stack must be running: docker compose -f stacks/n8n/compose.yaml up -d
#   - Workflow JSON files must exist in workflows/

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$REPO_ROOT/stacks/n8n/compose.yaml"
WORKFLOWS_DIR="$REPO_ROOT/workflows"

if [ -z "$(ls -A "$WORKFLOWS_DIR"/*.json 2>/dev/null)" ]; then
  echo "No workflow JSON files found in workflows/"
  echo "Run ./scripts/export-workflows.sh first, or add workflow files manually."
  exit 1
fi

echo "Importing workflows from workflows/ into n8n ..."

docker compose -f "$COMPOSE_FILE" exec n8n \
  n8n import:workflow --input=/home/node/workflows

echo ""
echo "Done. Open http://localhost to see imported workflows."
