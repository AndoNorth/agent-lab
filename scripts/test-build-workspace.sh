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
# A layer file named like a top-level layer file, deeper down, replaces the template's file and is not mistaken for the layer README.
mkdir -p "$src/workspaces/agent-lab/adr"
echo 'the layer adr index' >"$src/workspaces/agent-lab/adr/README.md"
# A target file of known shape, so the inventory's verify list has a typed expectation.
cat >"$src/workspaces/agent-lab/targets.yaml" <<'YAML'
default: app
targets:
  - id: app
    kind: real
    verify:
      - cd python && uv run --frozen pytest
      - cd web && npm test
    write: true
YAML
git -C "$src" init -q && git -C "$src" add -A && git -C "$src" commit -q -m first
c1="$(git -C "$src" rev-parse HEAD)"
built() { jq -r .commit "$1/.workspace-build.json"; }
B() { "$root/scripts/build-workspace.sh" "$dest" "$@" --repo "$src" >/dev/null; }

B "$c1"
same "first build records its commit" "$c1" "$(built "$dest")"
same "the build file names the layer" "agent-lab" "$(jq -r .layer "$dest/.workspace-build.json")"
[ ! -e "$dest/.deployed-from" ] && ok "a build leaves no .deployed-from" || fail ".deployed-from is still written"
git -C "$dest" ls-files --error-unmatch .workspace-build.json >/dev/null 2>&1 && ok "the build file is committed, so a sandbox cut from the copy holds it" || fail "the build file is not committed"
same "the inventory lists the template's agents" '["investigator","observer","shaper","worker"]' "$(jq -c .inventory.agents "$dest/.workspace-build.json")"
same "the inventory lists the template's skills" '["drawio","grill-with-docs","superpowers-spec","to-spec"]' "$(jq -c .inventory.skills "$dest/.workspace-build.json")"
same "the inventory lists hook scripts" '["deny-dangerous.sh","local-cases.sh","test-guard.sh"]' "$(jq -c .inventory.hook_scripts "$dest/.workspace-build.json")"
same "the inventory lists the scripts under .claude" '["platform-preflight.sh","preflight.sh"]' "$(jq -c .inventory.scripts "$dest/.workspace-build.json")"
same "the guard's pattern count is the non-comment lines of both pattern files" \
	"$(cat "$dest"/.claude/hooks/*patterns.txt | grep -cEv '^[[:space:]]*(#|$)')" "$(jq .inventory.guard_patterns "$dest/.workspace-build.json")"
same "each pipeline lists the agents its steps name" '[{"id":"default","agents":["worker"]},{"id":"investigate-first","agents":["investigator","worker"]},{"id":"shaped","agents":["shaper","worker"]},{"id":"spec-only","agents":["shaper"]}]' \
	"$(jq -c .inventory.pipelines "$dest/.workspace-build.json")"
same "the target's verify commands are listed whole, in order" '["cd python && uv run --frozen pytest","cd web && npm test"]' "$(jq -c .inventory.verify "$dest/.workspace-build.json")"
[ -f "$dest/repos/agent-lab.md" ] && grep -q 'agent-lab engine' "$dest/AGENTS.md" && ok "the layer's card and AGENTS.md addition are in the copy" || fail "the layer is missing from the copy"
jq -e '.permissions.deny | index("Bash(git push:*)")' "$dest/.claude/settings.json" >/dev/null \
	&& jq -e '.permissions.allow | index("Bash(npm run build:*)")' "$dest/.claude/settings.json" >/dev/null \
	&& ok "settings keep the template's push denial and gain the layer's allowances" || fail "settings were not merged"
cmp -s "$src/workspace-template/README.md" "$dest/README.md" && ok "the layer's README does not replace the template's" || fail "layer README replaced the template's"

same "a layer file named README.md below the top level replaces the template's" "the layer adr index" "$(cat "$dest/adr/README.md")"

# Run state, as a run and the hc harness leave it: committed snapshots, a worktree, and uncommitted edits.
mkdir -p "$dest/runs/r1" "$dest/artifacts/r1" "$dest/worktrees/agent-lab"
echo '{"id":"r1","state":"implementing"}' >"$dest/runs/r1/run.json"
echo 'the plan' >"$dest/artifacts/r1/plan.md"
echo 'half-done work' >"$dest/worktrees/agent-lab/notes.txt"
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
same "rebuild records the new commit" "$c2" "$(built "$dest")"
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

# A build takes the lock hc dispatch holds in the same folder, and waits or refuses without touching the copy.
head_before="$(git -C "$dest" rev-parse HEAD)"
( flock 9; touch "$work/lock-held"; for _ in $(seq 300); do [ -e "$work/release" ] && break; sleep 0.1; done ) 9>"$dest/.git/sfct-dispatch.lock" &
holder=$!
for _ in $(seq 100); do [ -e "$work/lock-held" ] && break; sleep 0.1; done
if SFCT_BUILD_LOCK_WAIT_S=1 "$root/scripts/build-workspace.sh" "$dest" "$c2" --repo "$src" >/dev/null 2>&1; then fail "a build ran while the dispatch lock was held"; else ok "a build refuses while the dispatch lock is held"; fi
same "a refused build leaves the copy's commit" "$head_before" "$(git -C "$dest" rev-parse HEAD)"
same "a refused build leaves the copy's files at the older build" "$c1" "$(built "$dest")"
grep -q 'A new core rule' "$dest/.claude/agents/worker.md" && fail "a refused build changed core files" || ok "a refused build leaves core files untouched"
touch "$work/release"
wait "$holder"
B "$c2"
same "the build runs once the lock is free" "$c2" "$(built "$dest")"

# hc dispatch builds at run start inside the lock it holds, open on fd 9 (hc_dispatch.py): the build uses that lock
# instead of waiting on it, and leaves it held for the snapshot and worktree add that follow in the same lock.
(
	flock 9
	SFCT_BUILD_LOCK_WAIT_S=1 "$root/scripts/build-workspace.sh" "$dest" "$c1" --repo "$src" >/dev/null 2>&1 && echo built >"$work/inner"
	if flock -n "$dest/.git/sfct-dispatch.lock" true; then echo free; else echo held; fi >"$work/inner-after"
) 9>"$dest/.git/sfct-dispatch.lock"
same "a build inside the caller's dispatch lock runs" "built" "$(cat "$work/inner" 2>/dev/null || true)"
same "a build inside the caller's dispatch lock builds its commit" "$c1" "$(built "$dest")"
same "the caller still holds the dispatch lock after the build" "held" "$(cat "$work/inner-after")"

# A destination path with a space still rebuilds: the second build reads the manifest the first one wrote.
spaced="$work/a copy"
"$root/scripts/build-workspace.sh" "$spaced" "$c1" --repo "$src" >/dev/null && "$root/scripts/build-workspace.sh" "$spaced" "$c2" --repo "$src" >/dev/null \
	&& same "a destination with a space rebuilds" "$c2" "$(built "$spaced")" || fail "a destination with a space failed to rebuild"

# The copy must not be inside the source repository.
if "$root/scripts/build-workspace.sh" "$src/inside" "$c1" --repo "$src" >/dev/null 2>&1; then fail "a build into the source repository was allowed"; else ok "a build into the source repository is refused"; fi

[ "$fails" -eq 0 ] && echo "build-workspace ok" || { echo "build-workspace: $fails failed"; exit 1; }
