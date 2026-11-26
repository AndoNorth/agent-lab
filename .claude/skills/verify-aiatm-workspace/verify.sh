#!/usr/bin/env bash
# Checks the AI workspace template with scripts/check-workspace-template.sh. Needs no stack.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/../verify-aiatm-shared/scripts/env.sh"
"$AIATM_VERIFY_REPO_ROOT/scripts/check-workspace-template.sh" "$@"
