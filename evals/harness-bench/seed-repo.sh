#!/usr/bin/env bash
# Build the throwaway bare repo (origin) holding the seeded issue repo. Idempotent: rebuilds it. env: AIATM_ISSUE_ID
set -euo pipefail
source "$(dirname "$0")/lib.sh"
rm -rf "$DATA/origin.git" "$DATA/seed-work"
git init -q --bare -b main "$DATA/origin.git"
git clone -q "$DATA/origin.git" "$DATA/seed-work" 2>/dev/null
cp -r "$ISSUE_DIR/$(issue_field repo_dir)/." "$DATA/seed-work/"
cd "$DATA/seed-work"
git add -A
git -c user.name=spike -c user.email=spike@example.invalid commit -q -m "seed: $AIATM_ISSUE_ID"
git push -q origin HEAD:main
echo "origin: $DATA/origin.git"
