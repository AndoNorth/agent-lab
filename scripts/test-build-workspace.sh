#!/usr/bin/env bash
# Tests build-workspace.sh against a copy of this repo's real template and layer: a rebuild at a newer commit brings in
# core changes and drops removed files, and leaves the copy's run records, artifacts, worktrees and uncommitted work alone.
# Needs no stack. Usage: scripts/test-build-workspace.sh
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
fails=0
ok() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
same() { # <name> <expected> <actual>
	[ "$2" = "$3" ] && ok "$1" || fail "$1 (expected '$2', got '$3')"
}
# The test's commits carry their own identity, never the contributor's.
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.invalid GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.invalid

src="$work/src" dest="$work/deployed"
mkdir "$src"
git -C "$root" archive HEAD workspace-template workspaces | tar -x -C "$src"
git -C "$src" init -q && git -C "$src" add -A && git -C "$src" commit -q -m first
c1="$(git -C "$src" rev-parse HEAD)"
B() { "$root/scripts/build-workspace.sh" "$dest" "$@" --repo "$src" >/dev/null; }

B "$c1"
same "first build records its commit" "$c1" "$(cat "$dest/.deployed-from")"
[ -f "$dest/repos/ai-atm-n8n.md" ] && grep -q 'software factory engine' "$dest/AGENTS.md" && ok "the layer's card and AGENTS.md addition are in the copy" || fail "the layer is missing from the copy"
[ "$(jq -r '.permissions.deny[0]' "$dest/.claude/settings.json")" = "Bash(git push:*)" ] \
	&& jq -e '.permissions.allow | index("Bash(npm run build:*)")' "$dest/.claude/settings.json" >/dev/null \
	&& ok "settings keep the template's push denial and gain the layer's allowances" || fail "settings were not merged"
[ ! -e "$dest/README.md" ] || grep -q 'AI workspace template' "$dest/README.md" && ok "the layer's README does not replace the template's" || fail "layer README replaced the template's"

# Run state, as a run and the hc harness leave it: committed snapshots, a worktree, and uncommitted edits.
mkdir -p "$dest/runs/r1" "$dest/artifacts/r1" "$dest/worktrees/ai-atm-n8n"
echo '{"id":"r1","state":"implementing"}' >"$dest/runs/r1/run.json"
echo 'the plan' >"$dest/artifacts/r1/plan.md"
echo 'half-done work' >"$dest/worktrees/ai-atm-n8n/notes.txt"
git -C "$dest" add runs artifacts && git -C "$dest" commit -q -m "hc snapshot"
echo '{"id":"r1","state":"waiting for review"}' >"$dest/runs/r1/run.json"
echo 'unsaved' >"$dest/runs/r1/scratch.txt"
echo 'staged by a run' >"$dest/staged.txt" && git -C "$dest" add staged.txt
snapshot="$(cd "$dest" && find runs artifacts worktrees staged.txt -type f | LC_ALL=C sort | xargs sha256sum)"
snap_head="$(git -C "$dest" rev-parse HEAD)"

# A later commit changes a core file, adds one and drops one.
echo '- A new core rule.' >>"$src/workspace-template/.claude/agents/worker.md"
echo 'new' >"$src/workspace-template/adr/new-note.md"
git -C "$src" rm -q workspace-template/intent/README.md
git -C "$src" add -A && git -C "$src" commit -q -m second
c2="$(git -C "$src" rev-parse HEAD)"

B "$c2"
same "rebuild records the new commit" "$c2" "$(cat "$dest/.deployed-from")"
grep -q 'A new core rule' "$dest/.claude/agents/worker.md" && ok "a changed core file arrives" || fail "a changed core file did not arrive"
[ -f "$dest/adr/new-note.md" ] && ok "a new core file arrives" || fail "a new core file did not arrive"
[ ! -e "$dest/intent/README.md" ] && ok "a file the commit dropped is removed" || fail "a dropped file is still there"
same "run records, artifacts, worktrees and uncommitted work are byte-identical" "$snapshot" \
	"$(cd "$dest" && find runs artifacts worktrees staged.txt -type f | LC_ALL=C sort | xargs sha256sum)"
same "the snapshot commit is still in the history" "$snap_head" "$(git -C "$dest" rev-parse HEAD~1)"
same "a file staged by a run stays staged, not committed" "A  staged.txt" "$(git -C "$dest" status --short -- staged.txt)"
same "the build commit holds only managed paths" "" "$(git -C "$dest" show --name-only --format= HEAD | grep -E '^(runs|artifacts|worktrees|staged)' || true)"

# Building the older commit again goes back, still keeping state.
B "$c1"
grep -q 'A new core rule' "$dest/.claude/agents/worker.md" && fail "an older build kept a newer core change" || ok "building an older commit restores its core files"
[ -f "$dest/intent/README.md" ] && ok "a file dropped later is back at the older commit" || fail "older build lacks a file"
[ -f "$dest/runs/r1/scratch.txt" ] && ok "state survives a rebuild at an older commit" || fail "state lost at older commit"

# The copy must not be inside the source repository.
if "$root/scripts/build-workspace.sh" "$src/inside" "$c1" --repo "$src" >/dev/null 2>&1; then fail "a build into the source repository was allowed"; else ok "a build into the source repository is refused"; fi

[ "$fails" -eq 0 ] && echo "build-workspace ok" || { echo "build-workspace: $fails failed"; exit 1; }
