#!/usr/bin/env bash
# export-workflows.sh
#
# Exports all n8n workflows as individual JSON files into the workflows/ directory.
# Files are committed to git for version control and sharing.
#
# Usage:
#   ./scripts/export-workflows.sh
#
# Requirements:
#   - Docker stack must be running: docker compose -f stacks/n8n/compose.yaml up -d

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
COMPOSE_FILE="$REPO_ROOT/stacks/n8n/compose.yaml"

echo "Exporting n8n workflows to workflows/ ..."

docker compose -f "$COMPOSE_FILE" exec n8n \
  n8n export:workflow --backup --output=/home/node/workflows

echo ""
echo "Done. Workflow files written to: $REPO_ROOT/workflows/"
echo "Review changes with: git diff workflows/"
echo "Commit them with:    git add workflows/ && git commit -m 'chore: export workflows'"
