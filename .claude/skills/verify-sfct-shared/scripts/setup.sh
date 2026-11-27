#!/usr/bin/env bash
# One-time setup for the web domain: installs the pinned Playwright into .claude/skills/node_modules (gitignored).
# The browser is the Chromium Playwright already has under ~/.cache/ms-playwright, or one that `npx playwright install chromium` fetches.
# Usage: setup.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

(cd "$SFCT_VERIFY_SKILLS_ROOT" && npm ci --no-audit --no-fund)
if [ -z "$SFCT_VERIFY_CHROME" ] || [ ! -x "$SFCT_VERIFY_CHROME" ]; then
	(cd "$SFCT_VERIFY_SKILLS_ROOT" && npx playwright install chromium)
fi
echo "setup: Playwright $("$SFCT_VERIFY_SKILLS_ROOT/node_modules/.bin/playwright" --version) is installed"
