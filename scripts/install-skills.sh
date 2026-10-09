#!/usr/bin/env bash
# install-skills.sh
#
# Restores the skills listed in skills-lock.json into .claude/skills/ (not tracked in git).
# Run after a fresh checkout. To add or update a skill:
#   npx skills add <owner/repo> --skill <name> --full-depth -a claude-code -y
# then commit skills-lock.json.
#
# Usage:
#   ./scripts/install-skills.sh

set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

node - skills-lock.json <<'NODEJS'
const fs = require('fs');
const { execSync } = require('child_process');
const { skills } = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
for (const [name, meta] of Object.entries(skills)) {
  console.log(`installing skill: ${name} (${meta.source})`);
  execSync(`npx --yes skills add ${meta.source} --skill ${name} --full-depth -a claude-code -y`, { stdio: 'inherit' });
}
NODEJS
