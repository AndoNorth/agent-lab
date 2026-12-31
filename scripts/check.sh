#!/usr/bin/env bash
# Local quality gate: env names, and for the Python and web code format check, lint, type check and unit tests.
# Not the slow stack checks (check-ticket-agent.sh and friends). Needs uv, a running Docker (the built workspace copy's preflight checks for the CLI, and the
# stack network test uses the daemon) and the web deps (`cd web && vp install`).
set -euo pipefail
cd "$(dirname "$0")/.."
# As a pre-push hook in a linked worktree git exports GIT_DIR, which would point the scratch repos below at the real one.
unset $(git rev-parse --local-env-vars)

echo "== env names"
./scripts/check-env-names.sh

echo "== workspace template"
./scripts/check-workspace-template.sh >/dev/null
./workspace-template/.claude/hooks/test-guard.sh | tail -1
deployed="$(mktemp -d)"
trap 'rm -rf "$deployed"' EXIT
./scripts/build-workspace.sh "$deployed/copy" >/dev/null
./scripts/check-workspace-template.sh "$deployed/copy" | grep -E "^FAIL|workspace template" 
"$deployed/copy/.claude/hooks/test-guard.sh" | tail -1
./scripts/test-build-workspace.sh >/dev/null

echo "== verify-owed"
./scripts/test-verify-owed.sh | tail -1

echo "== verify run"
./scripts/test-verify-run.sh | tail -1

echo "== live pass cleanup"
./scripts/test-live-pass-cancel.sh | tail -1

echo "== live check refusals"
./scripts/test-check-live.sh | tail -1

echo "== stack network"
./scripts/test-stack-network.sh | grep -E "^FAIL|^stack network"

echo "== prune stale stacks"
./scripts/test-prune-stale.sh | grep -E "^FAIL|failure"

echo "== python: format, lint, tests"
(
  cd python
  uv run --frozen ruff format --check
  uv run --frozen ruff check
  uv run --frozen pytest -q
)

echo "== web: format, lint, types, tests"
(
  cd web
  npm run --silent fmt:check
  npm run --silent lint
  npx tsc -b
  npm test --silent
)

echo "All checks passed."
