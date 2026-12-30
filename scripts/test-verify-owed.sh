#!/usr/bin/env bash
# Journeys for scripts/verify-owed.sh, scripts/install-hooks.sh and scripts/export-diagrams.sh: each runs a real
# `git commit` or `git push` in a scratch clone with a bare remote and the hooks registered, so a gate that silently
# passes fails here. The diagram export runs with a stand-in docker in place of draw.io.
# Also checks that every area= and verify= value in .gitattributes names something that exists.
set -uo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_TERMINAL_PROMPT=0
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
unset SKIP SFCT_VERIFY_EVIDENCE_DIR $(git rev-parse --local-env-vars)
fails=0 n=0
ok() { n=$((n + 1)); echo "ok   $*"; }
bad() { n=$((n + 1)); fails=$((fails + 1)); echo "FAIL $*"; [ -z "${out:-}" ] || sed 's/^/     | /' <<<"$out"; }
# Asserts on $out and $rc from the last git command.
expect() { # <label> <pass|stop> [text the output must hold...]
	local label="$1" want="$2" t
	shift 2
	if [ "$want" = pass ] && [ "$rc" != 0 ]; then bad "$label: expected the command to succeed, rc=$rc"; return; fi
	if [ "$want" = stop ] && { [ "$rc" = 0 ] || ! grep -q 'push stopped' <<<"$out"; }; then bad "$label: expected 'push stopped' and a failure, rc=$rc"; return; fi
	for t in "$@"; do grep -qF -- "$t" <<<"$out" || { bad "$label: output lacks '$t'"; return; }; done
	ok "$label"
}
run() { out="$("$@" 2>&1)"; rc=$?; }

# A scratch clone with the real script and tags, stand-in skills and a bare remote. $1 = name.
mkclone() {
	local c="$work/$1"
	git init -q --bare "$work/$1.git"
	git init -q -b main "$c"
	cd "$c" || exit 1
	git remote add origin "$work/$1.git"
	mkdir -p web docs workspace-template python/ticket_agent python/agent_runner/harness .claude/skills/verify-sfct-shared/scripts
	cp "$repo/.gitattributes" .
	echo '.verify-evidence/' >.gitignore
	echo a >web/app.ts; echo a >docs/guide.md; echo a >workspace-template/t.md; echo a >python/ticket_agent/w.py
	echo a >python/agent_runner/harness/hc_dispatch.py
	git add -A && git commit -qm base >/dev/null
}
# Stand-in skills: web ships a Playwright spec and dispatch a drive script, as the real ones do.
addscript() {
	mkdir -p scripts .claude/skills/verify-sfct-web .claude/skills/verify-sfct-dispatch
	cp "$repo/scripts/verify-owed.sh" "$repo/scripts/install-hooks.sh" "$repo/scripts/export-diagrams.sh" scripts/
	touch .claude/skills/verify-sfct-web/verify.spec.ts
	printf '#!/bin/sh\n' >.claude/skills/verify-sfct-dispatch/drive.sh && chmod +x .claude/skills/verify-sfct-dispatch/drive.sh
	# The workspace domain runs inline through run.sh: the stand-in fails when FAKE_WORKSPACE_FAIL is set.
	printf '#!/bin/sh\n[ -z "$FAKE_WORKSPACE_FAIL" ] && [ -z "$GIT_DIR" ]\n' >.claude/skills/verify-sfct-shared/scripts/run.sh
	chmod +x scripts/*.sh .claude/skills/verify-sfct-shared/scripts/run.sh
	git add -A && gc "add scripts"
	git push -q origin main && git fetch -q origin
	scripts/install-hooks.sh >/dev/null 2>&1
}
# proof <domain> [png]: a passing run of the domain at HEAD, as run.sh would keep it.
proof() {
	local d="$1" dir=".verify-evidence/$1/r1"
	mkdir -p "$dir/screenshots"
	printf '{"verdict":"PASS","commit":"%s"}\n' "$(git rev-parse HEAD)" >"$dir/summary.json"
	[ "${2:-}" != png ] || printf 'x' >"$dir/screenshots/01.png"
	ln -sfn r1 ".verify-evidence/$d/latest"
}
# Commits everything; the commit hook's note is not the journey's output.
gc() { git add -A; git commit -qm "$1" >/dev/null 2>&1; }
push() { run git push origin "$@"; }

# 1. the commit note, and 2-5: web owes a run with a screenshot, and a later edit makes it stale
mkclone j1; addscript
git checkout -q -b feat/web
echo b >>web/app.ts; git add -A; run git commit -qm web
expect "1 commit names what the branch will owe" pass "adds to what the branch owes before push: web"
push feat/web
expect "2 push stops with no web run" stop "web with screenshots" "not run" ".claude/skills/verify-sfct-shared/scripts/run.sh web"
proof web
push feat/web
expect "3 push stops when the passing run kept no screenshot" stop "no screenshots in the run"
proof web png
push feat/web
expect "4 push goes through with a passing run and a screenshot" pass "PASS at"
echo c >>web/app.ts; gc more
push feat/web
expect "5 push stops once tagged files change after the run" stop "stale: tagged files changed"

# 6. docs only
mkclone j6; addscript
git checkout -q -b docs/x; echo b >>docs/guide.md; gc docs
push docs/x
expect "6 docs-only change owes nothing and pushes" pass "owes: nothing beyond scripts/check.sh"

# 7 and 8. dispatch: a tmp/ check branch passes, a feature branch stops, SKIP passes it
mkclone j7; addscript
git checkout -q -b fix/dispatch; echo b >>python/agent_runner/harness/hc_dispatch.py; gc dispatch
push HEAD:refs/heads/tmp/check-dispatch
expect "7a push to a tmp/ check branch goes through" pass
push fix/dispatch
expect "7b push of the same change to a feature branch stops" stop "dispatch with screenshots"
SKIP=verify-owed push fix/dispatch
expect "8 SKIP=verify-owed pushes an unproven change" pass
run git push origin --delete fix/dispatch
expect "8b deleting a remote branch is not gated" pass

# 9. the workspace domain runs inline, and a failing run stops the push
mkclone j9; addscript
git checkout -q -b feat/ws; echo b >>workspace-template/t.md; echo b >>workspace-template/t.sh; gc ws
push feat/ws
expect "9a workspace change runs the domain inline and pushes" pass "ran it here: PASS"
git checkout -q -b feat/ws2 main; echo b >>workspace-template/t.sh; gc ws2
FAKE_WORKSPACE_FAIL=1 push feat/ws2
expect "9b a failing inline workspace run stops the push" stop "ran it here: FAIL"

# 10. workflow owed stops a push with no passing run, and goes through once run.sh workflow passes at HEAD
mkclone j10; addscript
git checkout -q -b feat/wrapper; echo b >>python/ticket_agent/w.py; gc wrapper
push feat/wrapper
expect "10a push stops with no workflow run" stop "workflow" ".claude/skills/verify-sfct-shared/scripts/run.sh workflow"
proof workflow
push feat/wrapper
expect "10b push goes through with a passing workflow run" pass "PASS at"

# 21. sandbox owed is reported and never stops a push
mkclone j21; addscript
git checkout -q -b feat/live; echo a >scripts/live-pass.sh; gc live
push feat/live
expect "21 sandbox owed is reported only and pushes" pass "owes: sandbox" "reported only, never stops a push"

# 11. a second worktree of the clone, never set up, runs the shared hooks
mkclone j11; addscript
git worktree add -q -b feat/second "$work/j11-second" main
(
	cd "$work/j11-second" && echo b >>web/app.ts && git add -A && git commit -qm second >/dev/null 2>&1
)
cd "$work/j11-second" && push feat/second
expect "11 a worktree the setup never ran in is still gated" stop "web with screenshots"

# 12. a branch cut before the script existed has no script to run: the hook lets it through
mkclone j12
git checkout -q -b old
echo b >>web/app.ts; gc old
git checkout -q main; addscript
git checkout -q old
push old
expect "12 a branch from before the script pushes as it did" pass

# 13. no origin/main to compare with
mkclone j13; addscript
git checkout -q -b feat/web; echo b >>web/app.ts; gc web
git update-ref -d refs/remotes/origin/main
push feat/web
expect "13 a missing origin/main reports and passes" pass "no origin/main to compare with"

# 14. --markdown names each owed domain with its verdict
mkclone j14; addscript
git checkout -q -b feat/web; echo b >>web/app.ts; gc web
proof web png
run scripts/verify-owed.sh --markdown
expect "14 --markdown lists the passing run and its screenshot count" pass '- [x] `run.sh web`: PASS at' "1 screenshots"

# 17. a linked worktree: git exports GIT_DIR to the hook, which the inline workspace run must not see
mkclone j17; addscript
git worktree add -q -b feat/ws "$work/j17-second" main
(
	cd "$work/j17-second" && echo b >>workspace-template/t.sh && git add -A && git commit -qm ws >/dev/null 2>&1
)
cd "$work/j17-second" && push feat/ws
expect "17 the inline workspace run in a linked worktree gets no GIT_DIR" pass "ran it here: PASS"

# 18. a branch that is not checked out cannot be judged
mkclone j18; addscript
git checkout -q -b feat/web; echo b >>web/app.ts; gc web; git checkout -q main
push feat/web
expect "18 pushing a branch that is not checked out stops" stop "not the checked-out HEAD"

# 19. tags are not gated: a release tag goes through from a branch that owes a run
mkclone j19; addscript
git checkout -q -b feat/web; echo b >>web/app.ts; gc web; git tag v9.9.9
push v9.9.9
expect "19 a tag push is not gated" pass

# 20. workspace markdown (agent and skill definitions) owes the inline workspace run, unlike other markdown
mkclone j20; addscript
git checkout -q -b feat/agent; echo b >>workspace-template/t.md; gc agent
push feat/agent
expect "20 a workspace markdown change owes the inline workspace run" pass "owes: workspace" "ran it here: PASS"

# 21-26. diagrams: a changed source owes an export drawn from it, and embeds that name real exports, at push.
# The stand-in docker draws a fixed SVG where draw.io's -o names, so export-diagrams.sh stamps it as it would a real one.
mkdir -p "$work/bin"
cat >"$work/bin/docker" <<'SH'
#!/bin/sh
[ "$1" = run ] || exit 0
while [ $# -gt 0 ]; do
	case "$1" in -v) host="${2%%:*}" ;; -o) out="$2" ;; esac
	shift
done
printf '<?xml version="1.0"?>\n<svg xmlns="http://www.w3.org/2000/svg"/>' >"$host/${out#/data/}"
SH
chmod +x "$work/bin/docker"
export_diagrams() { run env PATH="$work/bin:$PATH" scripts/export-diagrams.sh; }
mkclone j21; addscript
mkdir -p docs/diagrams
cp "$repo/docs/diagrams/01-system-context.drawio" "$repo/docs/diagrams/04-pipeline-run.drawio" docs/diagrams/
echo '![Pipeline run](diagrams/04-pipeline-run.drawio.svg)' >>docs/guide.md
export_diagrams; gc diagrams; git push -q origin main >/dev/null 2>&1 && git fetch -q origin
git checkout -q -b docs/diagram
sed 's/Pipeline file/Pipeline files/' docs/diagrams/04-pipeline-run.drawio >"$work/edit" && mv "$work/edit" docs/diagrams/04-pipeline-run.drawio
gc "edit a label"
push docs/diagram
expect "21 a diagram source edited without a new export stops the push" stop "owes: diagrams" "stale: docs/diagrams/04-pipeline-run.drawio.svg" "run: scripts/export-diagrams.sh"
export_diagrams
expect "22a the export redraws the stale diagram" pass "exported docs/diagrams/04-pipeline-run.drawio.svg"
grep -q 01-system-context <<<"$out" && bad "22b the export redrew a current diagram" || ok "22b the export leaves a current diagram alone"
push docs/diagram
expect "23 a new export left uncommitted still stops, as the pushed commit is judged" stop "stale at"
gc export; push docs/diagram
expect "24 the committed export pushes" pass "owes: diagrams" "current at"
run scripts/verify-owed.sh --markdown
expect "24b --markdown lists the diagram check" pass '- [x] `scripts/export-diagrams.sh --check`: current at'
# A rename: the old export still draws, so its embed would keep showing the old diagram.
git checkout -q -b docs/rename main
git mv docs/diagrams/04-pipeline-run.drawio docs/diagrams/04-run-steps.drawio; export_diagrams; gc rename
push docs/rename
expect "25a a renamed diagram's old export stops the push" stop "no source: docs/diagrams/04-pipeline-run.drawio.svg"
git rm -q docs/diagrams/04-pipeline-run.drawio.svg; gc "drop the old export"
push docs/rename
expect "25b an embed of the removed export stops the push" stop "broken embed: docs/guide.md embeds diagrams/04-pipeline-run.drawio.svg"
printf 'a\n![Run steps](diagrams/04-run-steps.drawio.svg)\n' >docs/guide.md; gc "embed the new name"
push docs/rename
expect "25c re-embedded at the new name, the rename pushes" pass "current at"
touch -t 203001010000 docs/diagrams/04-run-steps.drawio
run scripts/export-diagrams.sh --check
expect "26 a current export passes whatever the file times say" pass

# Tag values: every area is a domains.yaml id and every verify value a verify-sfct skill or diagrams.
cd "$repo" || exit 1
check_tags() { # <attributes file> <domains.yaml> <skills dir>
	local line v bad=0
	while read -r line; do
		for v in $(grep -oE '(^| )area=[^ ]+' <<<"$line" | cut -d= -f2); do
			grep -qE "^\s*- id: $v\s*$" "$2" || { echo "area=$v is not an id in $2"; bad=1; }
		done
		for v in $(grep -oE '(^| )verify=[^ ]+' <<<"$line" | cut -d= -f2 | tr , ' '); do
			[ -f "$3/verify-sfct-$v/SKILL.md" ] || [ "$v" = diagrams ] || { echo "verify=$v has no skill verify-sfct-$v"; bad=1; }
		done
	done <"$1"
	return "$bad"
}
out="$(check_tags .gitattributes workspaces/agent-lab/domains.yaml .claude/skills)"
[ -z "$out" ] && ok "15 every area and verify tag names a real id, skill or diagrams" || { rc=1; bad "15 tags name unknown values"; }
printf 'x/** area=nowhere verify=web,nosuch\n' >"$work/bad-attrs"
out="$(check_tags "$work/bad-attrs" workspaces/agent-lab/domains.yaml .claude/skills)"
grep -q 'area=nowhere' <<<"$out" && grep -q 'verify=nosuch' <<<"$out" && ! grep -q 'verify=web ' <<<"$out" && ok "16 the tag check catches an unknown area and an unknown skill" || { out="$out"; bad "16 the tag check missed a bad value"; }

echo "$((n - fails)) of $n checks passed"
[ "$fails" = 0 ]
