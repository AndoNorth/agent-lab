#!/usr/bin/env bash
# Publishes chosen evidence files to the orphan branch `verify-evidence` on origin and prints commit-pinned
# markdown links, so a reviewer can see the proof inside the pull request instead of on this machine.
#
# Usage: publish-evidence.sh [--dry-run] [--branch <code-branch>] [--evidence-dir <dir>]... <file>...
#   --evidence-dir  root(s) the files must live in (repeatable). Default: $AIATM_VERIFY_EVIDENCE_DIR.
#   --branch        code branch the evidence belongs to. Default: the current branch.
#   --dry-run       validate and list what would be published, push nothing.
#
# Output, one line per published file on stdout: <path relative to its evidence dir> TAB <markdown>.
# Images become ![name](.../blob/<commit>/<path>?raw=true), text files become [name](.../blob/<commit>/<path>).
#
# Safety rules:
#   - Refuses any file outside the evidence directories (symlinks are resolved first).
#   - Only screenshots (png, jpg, jpeg, gif, webp) and small text (log, txt, json, md); anything else is skipped.
#   - Skips files over 10 MiB.
#   - Replaces the home directory with ~ in text files, and runs gitleaks over what it is about to publish when installed.
#   - Builds the commit with git plumbing from a temporary index: the working tree, the current branch and the
#     default branch are never touched.
#   - Appends to the tip of verify-evidence with a plain (fast-forward) push, never forces, retries once on a lost race,
#     and refuses to use a branch whose tip lacks the .verify-evidence marker file.
#   - Existing evidence is immutable: re-publishing identical content is a no-op, different content at the same path is refused.
# Env: AIATM_VERIFY_EVIDENCE_BRANCH (default verify-evidence), AIATM_VERIFY_EVIDENCE_REMOTE (default origin).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/env.sh"

EVIDENCE_BRANCH="${AIATM_VERIFY_EVIDENCE_BRANCH:-verify-evidence}"
REMOTE="${AIATM_VERIFY_EVIDENCE_REMOTE:-origin}"
MARKER=".verify-evidence"
MAX_BYTES=$((10 * 1024 * 1024))

die() { echo "publish-evidence: $*" >&2; exit 1; }
git_() { git -C "$AIATM_VERIFY_REPO_ROOT" "$@"; }

dry_run=0
branch=""
roots=()
files=()
while [ $# -gt 0 ]; do
	case "$1" in
		--dry-run) dry_run=1 ;;
		--branch) branch="${2:?--branch needs a value}"; shift ;;
		--evidence-dir) roots+=("${2:?--evidence-dir needs a value}"); shift ;;
		-h|--help) sed -n '2,/^set -euo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; exit 0 ;;
		--*) die "unknown option $1" ;;
		*) files+=("$1") ;;
	esac
	shift
done
[ ${#files[@]} -gt 0 ] || die "no files given"
[ ${#roots[@]} -gt 0 ] || roots=("$AIATM_VERIFY_EVIDENCE_DIR")
[ -n "$branch" ] || branch="$(git_ branch --show-current)"
[ -n "$branch" ] || die "not on a branch; pass --branch"
[ "$EVIDENCE_BRANCH" != "$branch" ] || die "refusing to publish evidence onto the code branch $branch"
case "$EVIDENCE_BRANCH" in main|master) die "refusing to use $EVIDENCE_BRANCH as the evidence branch" ;; esac

# Web URL of the repository, for the links. Only GitHub is supported.
origin_url="$(git_ remote get-url origin)"
repo_path="$(printf '%s' "$origin_url" | sed -n 's#^\(git@\|ssh://git@\|https://\)github\.com[:/]\(.*[^/]\)$#\2#p' | sed 's#\.git$##')"
[ -n "$repo_path" ] || die "origin ($origin_url) is not a github.com remote"
link_base="https://github.com/$repo_path/blob"

real_roots=()
for root in "${roots[@]}"; do
	[ -d "$root" ] || die "evidence directory $root does not exist"
	real_roots+=("$(realpath "$root")")
done

slug="$(printf '%s' "$branch" | tr -c 'A-Za-z0-9._/-' '-' | sed 's#//*#/#g; s#^/##; s#/$##; s#\.\.#-#g')"
[ -n "$slug" ] || die "branch $branch has no usable directory name"

tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"' EXIT
stage="$tmp/stage"
mkdir -p "$stage"
home_re="$(printf '%s' "$HOME" | sed 's/[][\.*^$|/]/\\&/g')"

dests=()   # path inside the branch, parallel to rels
rels=()    # path relative to the evidence directory
kinds=()   # image or text
skipped=0
for file in "${files[@]}"; do
	[ -f "$file" ] || die "$file is not a file"
	real="$(realpath "$file")"
	rel=""
	for root in "${real_roots[@]}"; do
		case "$real" in "$root"/*) rel="${real#"$root"/}"; break ;; esac
	done
	[ -n "$rel" ] || die "refusing $file: it is outside the evidence directory (${real_roots[*]})"
	printf '%s' "$rel" | grep -Eq '^[A-Za-z0-9._/@+-]+$' || die "refusing $file: the path has characters that do not belong in a link"

	case "${real##*.}" in
		png|jpg|jpeg|gif|webp) kind=image ;;
		log|txt|json|md) kind=text ;;
		*) echo "publish-evidence: skipped $rel (only screenshots and small text are published)" >&2; skipped=$((skipped + 1)); continue ;;
	esac
	size="$(stat -c %s "$real")"
	if [ "$size" -gt "$MAX_BYTES" ]; then
		echo "publish-evidence: skipped $rel ($size bytes is over 10 MiB)" >&2; skipped=$((skipped + 1)); continue
	fi

	dest="$slug/$rel"
	mkdir -p "$stage/$(dirname "$dest")"
	if [ "$kind" = text ]; then
		sed "s|$home_re|~|g" "$real" > "$stage/$dest"
	else
		cp "$real" "$stage/$dest"
	fi
	dests+=("$dest"); rels+=("$rel"); kinds+=("$kind")
done
[ ${#dests[@]} -gt 0 ] || die "nothing publishable among the ${#files[@]} files"

if command -v gitleaks >/dev/null 2>&1; then
	gitleaks detect --no-git --no-banner --redact --source "$stage" >"$tmp/gitleaks.out" 2>&1 \
		|| { cat "$tmp/gitleaks.out" >&2; die "gitleaks found something in the files to publish"; }
fi

if [ "$dry_run" = 1 ]; then
	for i in "${!dests[@]}"; do echo "would publish ${dests[$i]} ($(stat -c %s "$stage/${dests[$i]}") bytes, ${kinds[$i]})"; done
	echo "would push to $REMOTE/$EVIDENCE_BRANCH as one new commit; $skipped skipped"
	exit 0
fi

# Builds one commit on top of the remote tip (or a root commit when the branch does not exist yet) in a temporary index.
# Sets COMMIT to the new commit, or to the current tip when everything was already published.
build_commit() {
	local tip="" i blob existing added=0
	if git_ ls-remote --exit-code --heads "$REMOTE" "$EVIDENCE_BRANCH" >/dev/null 2>&1; then
		git_ fetch -q "$REMOTE" "$EVIDENCE_BRANCH"
		tip="$(git_ rev-parse FETCH_HEAD)"
		git_ cat-file -e "$tip:$MARKER" 2>/dev/null \
			|| die "refusing to use existing branch $EVIDENCE_BRANCH: its tip has no $MARKER marker, so it is not an evidence branch"
	fi

	export GIT_INDEX_FILE="$tmp/index"
	rm -f "$GIT_INDEX_FILE"
	if [ -n "$tip" ]; then
		git_ read-tree "$tip"
	else
		printf 'Evidence published by .claude/skills/verify-aiatm-shared/scripts/publish-evidence.sh.\nOrphan branch: it shares no history with the code branches and is never merged.\n' > "$tmp/marker"
		git_ update-index --add --cacheinfo "100644,$(git_ hash-object -w "$tmp/marker"),$MARKER"
		added=1
	fi

	for i in "${!dests[@]}"; do
		blob="$(git_ hash-object -w "$stage/${dests[$i]}")"
		existing="$(git_ ls-files -s -- "${dests[$i]}" | awk '{print $2}')"
		if [ -n "$existing" ]; then
			[ "$existing" = "$blob" ] || die "refusing to change published evidence ${dests[$i]}: publish it under a new run id instead"
			continue
		fi
		git_ update-index --add --cacheinfo "100644,$blob,${dests[$i]}"
		added=$((added + 1))
	done

	if [ "$added" = 0 ]; then
		COMMIT="$tip"
		unset GIT_INDEX_FILE
		return 0
	fi
	local tree parent=()
	tree="$(git_ write-tree)"
	[ -z "$tip" ] || parent=(-p "$tip")
	COMMIT="$(git_ commit-tree "$tree" "${parent[@]}" -m "chore(skills): [no-issue] evidence for $branch")"
	unset GIT_INDEX_FILE
	PUSH_NEEDED=1
}

PUSH_NEEDED=0
for attempt in 1 2; do
	PUSH_NEEDED=0
	build_commit
	[ "$PUSH_NEEDED" = 1 ] || break
	if git_ push -q "$REMOTE" "$COMMIT:refs/heads/$EVIDENCE_BRANCH" 2>"$tmp/push.err"; then break; fi
	[ "$attempt" = 2 ] && { cat "$tmp/push.err" >&2; die "push to $REMOTE/$EVIDENCE_BRANCH failed twice; nothing was forced"; }
	echo "publish-evidence: push lost a race, retrying once on the new tip" >&2
done

echo "publish-evidence: $EVIDENCE_BRANCH at $COMMIT ($skipped skipped)" >&2
for i in "${!dests[@]}"; do
	name="$(basename "${rels[$i]}")"
	url="$link_base/$COMMIT/${dests[$i]}"
	if [ "${kinds[$i]}" = image ]; then
		printf '%s\t![%s](%s?raw=true)\n' "${rels[$i]}" "$name" "$url"
	else
		printf '%s\t[%s](%s)\n' "${rels[$i]}" "$name" "$url"
	fi
done
