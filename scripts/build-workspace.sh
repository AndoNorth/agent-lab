#!/usr/bin/env bash
# Builds a deployed AI workspace: workspace-template/ with a layer from workspaces/<name>/ on top, at one commit.
# Usage: build-workspace.sh DEST [COMMIT] [--layer NAME] [--repo DIR]
#   DEST      the deployed copy, its own git folder outside this repository (created and initialised when missing)
#   COMMIT    the commit of this repository to build from (default HEAD). Files come from that commit, never the working tree.
#   --layer   the layer under workspaces/ (default software-factory)
#
# A build owns only the files it laid down last time, listed in DEST/.git/sfct-managed. It replaces those, deletes the ones
# the commit dropped, and commits just those paths in DEST. Everything else in DEST (artifacts, run records, worktrees,
# a run's uncommitted edits) is never read or written. Run it at run start: the hc harness commits snapshots into DEST, so
# a build in the middle of a run would change files under it. It holds the dispatch lock while it writes.
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
layer=software-factory
dest="" commit=""
while [ $# -gt 0 ]; do
	case "$1" in
	--layer) layer="${2:?--layer needs a name}"; shift 2 ;;
	--repo) root="$(cd "${2:?--repo needs a directory}" && pwd)"; shift 2 ;;
	-h | --help) sed -n '2,12p' "$0"; exit 0 ;;
	-*) echo "unknown option $1" >&2; exit 2 ;;
	*) if [ -z "$dest" ]; then dest="$1"; elif [ -z "$commit" ]; then commit="$1"; else echo "too many arguments" >&2; exit 2; fi; shift ;;
	esac
done
[ -n "$dest" ] || { echo "usage: build-workspace.sh DEST [COMMIT] [--layer NAME] [--repo DIR]" >&2; exit 2; }
case "$layer" in *[!a-z0-9-]* | "") echo "invalid layer name" >&2; exit 2 ;; esac

sha="$(git -C "$root" rev-parse --verify --quiet "${commit:-HEAD}^{commit}")" || { echo "unknown commit ${commit:-HEAD}" >&2; exit 1; }
git -C "$root" cat-file -e "$sha:workspace-template" 2>/dev/null || { echo "$sha has no workspace-template/" >&2; exit 1; }
git -C "$root" cat-file -e "$sha:workspaces/$layer" 2>/dev/null || { echo "$sha has no workspaces/$layer/" >&2; exit 1; }

mkdir -p "$dest"
dest="$(cd "$dest" && pwd)"
case "$dest/" in "$root"/*) echo "DEST must be outside the repository: $dest" >&2; exit 1 ;; esac
if [ ! -e "$dest/.git" ]; then git -C "$dest" init -q; fi
gitdir="$(git -C "$dest" rev-parse --absolute-git-dir)"
managed="$gitdir/sfct-managed"

stage="$(mktemp -d)"
trap 'rm -rf "$stage"' EXIT
mkdir "$stage/core" "$stage/layer" "$stage/out"
git -C "$root" archive "$sha" workspace-template | tar -x -C "$stage/core" --strip-components=1
git -C "$root" archive "$sha" "workspaces/$layer" | tar -x -C "$stage/layer" --strip-components=2

cp -a "$stage/core"/. "$stage/out"/
# AGENTS.append.md and settings.add.json are merged into the template's files instead of replacing them.
(cd "$stage/layer" && find . -type f ! -path ./AGENTS.append.md ! -path ./settings.add.json ! -path ./README.md -print0 | xargs -0 -I{} cp --parents -p {} "$stage/out")
if [ -f "$stage/layer/AGENTS.append.md" ]; then cat "$stage/layer/AGENTS.append.md" >>"$stage/out/AGENTS.md"; fi
if [ -f "$stage/layer/settings.add.json" ]; then
	jq -s '.[0] as $a | .[1] as $b | $a | .permissions.allow = (($a.permissions.allow // []) + ($b.permissions.allow // []) | unique)
		| .permissions.deny = (($a.permissions.deny // []) + ($b.permissions.deny // []) | unique)' \
		"$stage/out/.claude/settings.json" "$stage/layer/settings.add.json" >"$stage/settings.json"
	mv "$stage/settings.json" "$stage/out/.claude/settings.json"
fi
(cd "$stage/out" && find . -type f -o -type l | sed 's|^\./||' | LC_ALL=C sort) >"$stage/new-list"

# hc dispatch takes this lock (hc_dispatch.py) around its snapshot and worktree add in the same folder, so a build
# must too: otherwise it can fail on index.lock or let a step snapshot a half-built copy.
exec 9>"$gitdir/sfct-dispatch.lock"
flock -w "${SFCT_BUILD_LOCK_WAIT_S:-120}" 9 || { echo "the dispatch lock on $dest is busy" >&2; exit 1; }

# Delete what an earlier build laid down and this commit dropped.
if [ -f "$managed" ]; then
	LC_ALL=C comm -23 <(LC_ALL=C sort "$managed") "$stage/new-list" | while IFS= read -r f; do rm -f -- "$dest/$f"; done
fi
(cd "$stage/out" && tar -c --files-from="$stage/new-list") | tar -x -C "$dest"

# Commit only the managed paths, so a run's staged or modified files are never swept into the build commit.
if [ -f "$managed" ]; then LC_ALL=C sort -u "$stage/new-list" "$managed" >"$stage/touched"; else cp "$stage/new-list" "$stage/touched"; fi
cp "$stage/new-list" "$managed"
git -C "$dest" add -A --pathspec-from-file="$stage/touched"
ident=()
[ -n "$(git -C "$dest" config user.name || true)" ] || ident=(-c user.name=sfct-build -c user.email=sfct-build@localhost)
msg="build: workspace-template and $layer layer at ${sha:0:12}"
if ! git -C "$dest" rev-parse --verify -q HEAD >/dev/null; then
	# git refuses a partial commit before the first one, and a folder with no history holds no run state to spare.
	git -C "$dest" "${ident[@]}" commit -q -m "$msg"
elif ! xargs -d '\n' -a "$stage/touched" git -C "$dest" diff --cached --quiet --; then
	git -C "$dest" "${ident[@]}" commit -q -m "$msg" --only --pathspec-from-file="$stage/touched"
fi
printf '%s\n' "$sha" >"$dest/.deployed-from"
flock -u 9
echo "built $dest from ${sha:0:12} (template + $layer)"
