#!/usr/bin/env bash
# Cut an engine release from the subjects since the last v* tag: compute the version, then publish a GitHub Release
# (which creates the tag at this commit) with the generated notes. Run by .github/workflows/release.yml.
#
#   scripts/release.sh --dry-run     # print the version and the notes; tag and publish nothing
#   scripts/release.sh               # needs gh, GH_TOKEN and a clone with all tags and history
#
# No commit is made: the version lives in the tag (python/engine_version.py reads it back).
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

dry=false
case "${1:-}" in
  --dry-run) dry=true ;;
  "") ;;
  *) echo "usage: scripts/release.sh [--dry-run]" >&2; exit 2 ;;
esac

# Exit 3 from the generator means nothing release-worthy: a clean stop, not a failure of the workflow.
rc=0
version="$(python3 python/changelog.py --next-version 2>/dev/null)" || rc=$?
if [ "$rc" -eq 3 ]; then
  echo "Nothing to release: no feat, fix, perf or breaking change since the last tag."
  exit 0
fi
[ "$rc" -eq 0 ] || { python3 python/changelog.py --next-version; exit "$rc"; }

if git rev-parse -q --verify "refs/tags/$version" >/dev/null; then
  echo "$version already exists." >&2
  exit 1
fi

notes="$(mktemp)"
trap 'rm -f "$notes"' EXIT
python3 python/changelog.py --end HEAD --output "$notes" 2>/dev/null

echo "Version: $version (from $(git describe --tags --abbrev=0 --match 'v[0-9]*' 2>/dev/null || echo 'no earlier tag'))"
echo "Commit:  $(git rev-parse HEAD)"
echo "--- notes ---"
cat "$notes"

if [ "$dry" = true ]; then
  echo "--- dry run: no tag or release created ---"
  exit 0
fi

gh release create "$version" --target "$(git rev-parse HEAD)" --title "$version" --notes-file "$notes"
echo "Published $version. Edit the Release on GitHub to add a summary above the generated list."
