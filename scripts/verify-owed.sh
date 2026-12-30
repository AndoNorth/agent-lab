#!/usr/bin/env bash
# Says which verify-sfct-* domains a branch owes, from the path tags in .gitattributes, and whether this
# worktree's evidence already proves each one at a commit that still covers the branch. A branch that owes
# diagrams has HEAD's diagram exports and their embeds checked here instead, with no evidence.
# Usage: verify-owed.sh [--note | --check | --pre-push | --markdown] [<base>]   (base defaults to origin/main)
#   --note       pre-commit: one line naming what the staged files add, never fails
#   --check      exit 1 when an owed domain has no passing run that still covers the branch
#   --pre-push   --check, reading git's ref lines on stdin: tmp/* refs, deletes and tags pass; SKIP=verify-owed passes
#   --markdown   the owed domains as Test plan checklist lines for a PR body
set -euo pipefail
mode=report base=""
while [ $# -gt 0 ]; do
	case "$1" in
	--note) mode=note ;;
	--check) mode=check ;;
	--markdown) mode=markdown ;;
	--pre-push)
		mode=check
		refs="$(cat)"
		break ;; # git appends the remote name and URL here: they are not a base
	*) base="$1" ;;
	esac
	shift
done
case ",${SKIP:-}," in *,verify-owed,*)
	echo "verify-owed: skipped by SKIP"
	exit 0 ;;
esac
if [ -n "${refs+x}" ]; then
	# Only a branch push that is neither a delete nor a tmp/* check branch is gated.
	gated=$(awk '$3 ~ /^refs\/heads\// && $3 !~ /^refs\/heads\/tmp\// && $2 !~ /^0+$/ {print $2}' <<<"$refs")
	[ -n "$gated" ] || exit 0
	# The check judges HEAD and the working tree, so it cannot vouch for a branch that is not checked out.
	head_sha="$(git rev-parse HEAD)"
	for sha in $gated; do
		[ "$sha" = "$head_sha" ] || {
			echo "verify-owed: pushing ${sha:0:8}, which is not the checked-out HEAD, so no run can be judged for it"
			echo "push stopped: push it from a worktree that has it checked out, or SKIP=verify-owed git push to push unproven"
			exit 1
		}
	done
fi
root="$(git rev-parse --show-toplevel)"
base="${base:-origin/main}"
report_only=" sandbox " # sandbox needs the owner's sandbox token and a GPU or an Anthropic key, so it is reported and never stops a push
evid="${SFCT_VERIFY_EVIDENCE_DIR:-$root/.verify-evidence}"
skills="$root/.claude/skills"

# Files changed from $1 to the working tree: "..." diffs from the branch point, ".." from the exact tree.
changed() {
	{
		git diff --name-only "$1${2:-...}HEAD"
		git diff --name-only HEAD
		git ls-files --others --exclude-standard
	} | sort -u
}
# path<TAB>area<TAB>verify for each path on stdin.
tags() {
	git check-attr --stdin area verify | awk -F': ' '
		{ v[$1, $2] = $3; p[$1] = 1 }
		END { for (f in p) printf "%s\t%s\t%s\n", f, v[f, "area"], v[f, "verify"] }'
}
# Domain names in a verify column, one per line. grep exits 1 on no match: keep going under pipefail.
domains() { cut -f3 | { grep -v -e '^unspecified$' -e '^unset$' -e '^set$' -e '^$' || true; } | tr , '\n' | sort -u; }
# web and dispatch drive a browser, so their run must keep a screenshot.
shots() { [ -f "$skills/verify-sfct-$1/verify.spec.ts" ] || [ -x "$skills/verify-sfct-$1/drive.sh" ]; }

if [ "$mode" = note ]; then
	owes="$(git diff --cached --name-only | tags | domains | paste -sd' ' -)"
	[ -z "$owes" ] || echo "verify-owed: this commit adds to what the branch owes before push: $owes (scripts/verify-owed.sh for details)"
	exit 0
fi
if ! git rev-parse -q --verify "$base^{commit}" >/dev/null; then
	echo "verify-owed: no $base to compare with, nothing checked"
	exit 0
fi
files="$(changed "$base")"
[ -n "$files" ] || {
	echo "nothing changed from $base"
	exit 0
}
table="$(printf '%s\n' "$files" | tags)"
areas="$(cut -f2 <<<"$table" | { grep -v -e '^unspecified$' -e '^$' || true; } | sort -u | paste -sd, -)"
untagged="$(awk -F'\t' '$2 == "unspecified" {print $1}' <<<"$table" | sort | paste -sd' ' -)"
owed="$(domains <<<"$table")"

# state: the run's standing in this worktree. Sets $state, $at and $png.
state="" at="" png=0
prove() {
	local d="$1" s="$evid/$1/latest/summary.json"
	state="not run" at="" png=0
	[ -f "$s" ] || return 0
	[ "$(jq -r .verdict "$s")" = PASS ] || { state="not run: the last run failed"; return 0; }
	at="$(jq -r .commit "$s")"
	if ! git cat-file -e "$at^{commit}" 2>/dev/null; then
		state="stale: commit ${at:0:8} is gone"
		return 0
	fi
	# Still covers the branch when nothing tagged with this domain changed since the proven commit.
	if changed "$at" .. | tags | domains | grep -qx "$d"; then
		state="stale: tagged files changed since ${at:0:8}"
		return 0
	fi
	png="$(find "$evid/$d/latest/" -name '*.png' 2>/dev/null | wc -l)" # the trailing slash follows the latest link
	png=$((png)) # macOS wc pads the count with spaces
	if shots "$d" && [ "$png" -eq 0 ]; then
		state="no screenshots in the run at ${at:0:8}"
		return 0
	fi
	state="PASS at ${at:0:8}"
}
# diagrams needs no stack or Docker and takes under a second, so it is checked here, on the commit being pushed.
# Sets $state and $why.
why=""
check_diagrams() {
	local head
	head="$(git rev-parse --short=8 HEAD)"
	if why="$(cd "$root" && unset $(git rev-parse --local-env-vars) && scripts/export-diagrams.sh --check HEAD 2>&1)"; then
		state="current at $head"
	else
		state="stale at $head"
	fi
}

if [ "$mode" = markdown ]; then
	for d in $owed; do
		if [ "$d" = diagrams ]; then
			check_diagrams
			case "$state" in
			current*) printf -- '- [x] `scripts/export-diagrams.sh --check`: %s\n' "$state" ;;
			*) printf -- '- [ ] `scripts/export-diagrams.sh --check`: %s\n' "$state" ;;
			esac
			continue
		fi
		prove "$d"
		case "$state" in
		PASS*) printf -- '- [x] `run.sh %s`: %s' "$d" "$state"; shots "$d" && printf ', %s screenshots' "$png" ;;
		*) printf -- '- [ ] `run.sh %s`: %s' "$d" "$state" ;;
		esac
		printf '\n'
	done
	exit 0
fi

echo "areas: ${areas:-none}"
[ -z "$untagged" ] || echo "untagged: $untagged"
[ -n "$owed" ] || {
	echo "owes: nothing beyond scripts/check.sh"
	exit 0
}
missing=0
for d in $owed; do
	need="$d"
	shots "$d" && need="$d with screenshots"
	if [ "$d" = diagrams ]; then
		check_diagrams
		printf 'owes: %-32s %s\n' "$need" "$state"
		case "$state" in current*) continue ;; esac
		sed 's/^/      /' <<<"$why"
		echo "      run: scripts/export-diagrams.sh, commit the exports it rewrote, and fix each embed it names"
		missing=1
		continue
	fi
	prove "$d"
	printf 'owes: %-32s %s\n' "$need" "$state"
	case "$state" in PASS*) continue ;; esac
	if [ "$d" = workspace ]; then # no stack and about 2 s: run it here
		# A hook's GIT_DIR would make run.sh resolve the wrong root and its scratch git init hit this clone.
		if (cd "$root" && unset $(git rev-parse --local-env-vars) && "$skills/verify-sfct-shared/scripts/run.sh" workspace >/dev/null 2>&1); then
			echo "      ran it here: PASS"
		else
			echo "      ran it here: FAIL, see .verify-evidence/workspace/latest"
			missing=1
		fi
		continue
	fi
	case "$report_only" in *" $d "*)
		echo "      reported only, never stops a push"
		continue ;;
	esac
	echo "      run: .claude/skills/verify-sfct-shared/scripts/run.sh $d"
	missing=1
done
if [ "$mode" = check ] && [ "$missing" = 1 ]; then
	echo "push stopped: run the domains above, or SKIP=verify-owed git push to push unproven"
	exit 1
fi
exit 0
