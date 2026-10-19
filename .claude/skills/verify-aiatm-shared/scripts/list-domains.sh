#!/usr/bin/env bash
# Lists every domain skill (a sibling verify-aiatm-<domain> that ships a verify.sh, a verify.spec.ts or a drive.sh) and its drivers.
# Usage: list-domains.sh
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

for dir in "$AIATM_VERIFY_SKILLS_ROOT"/verify-aiatm-*/; do
	name="$(basename "$dir")"
	[ "$name" = verify-aiatm-shared ] && continue
	drivers=()
	[ -x "$dir/verify.sh" ] && drivers+=(script)
	[ -f "$dir/verify.spec.ts" ] && drivers+=(playwright)
	[ -x "$dir/drive.sh" ] && drivers+=(axi)
	[ ${#drivers[@]} -gt 0 ] || continue
	printf '%-11s %s (%s)\n' "${name#verify-aiatm-}" "$name" "$(IFS=,; echo "${drivers[*]}" | sed 's/,/, /g')"
done
