#!/usr/bin/env bash
# Journeys for .claude/skills/verify-sfct-shared/scripts/run.sh in a scratch repo: the real run.sh and the shared
# scripts it sources, beside stand-in domain skills laid out as real ones are (sandbox: prepare.sh and verify.sh,
# workspace: verify.sh, lab: drive.sh). Each stand-in records that it ran, so a run that passes with a script
# skipped fails here. Needs git, jq and Docker (run.sh reads the isolated copy's containers at the end of a run).
set -uo pipefail
repo="$(cd "$(dirname "$0")/.." && pwd)"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_TERMINAL_PROMPT=0
export GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@example.com GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@example.com
unset SFCT_VERIFY_EVIDENCE_DIR SFCT_VERIFY_PROFILE SFCT_VERIFY_RUN_ID $(git rev-parse --local-env-vars)
export RAN="$work/ran"
fails=0 n=0
ok() { n=$((n + 1)); echo "ok   $*"; }
bad() { n=$((n + 1)); fails=$((fails + 1)); echo "FAIL $*"; sed 's/^/     | /' <<<"$out"; }

c="$work/clone"
skills="$c/.claude/skills"
mkdir -p "$skills/verify-sfct-shared"
git init -q -b main "$c"
cp -R "$repo/.claude/skills/verify-sfct-shared/scripts" "$skills/verify-sfct-shared/"
stand_in() { # <domain> <script>
	mkdir -p "$skills/verify-sfct-$1"
	printf '#!/bin/sh\necho %s/%s >>"$RAN"\n' "$1" "$2" >"$skills/verify-sfct-$1/$2"
	chmod +x "$skills/verify-sfct-$1/$2"
}
stand_in sandbox prepare.sh
stand_in sandbox verify.sh
stand_in workspace verify.sh
stand_in lab drive.sh
git -C "$c" add -A && git -C "$c" commit -qm base

# run_domain <domain>: runs run.sh with no driver named, as verify-owed.sh and the skills do. Sets $out, $rc, $ran.
run_domain() {
	rm -f "$RAN"
	out="$(cd "$c" && .claude/skills/verify-sfct-shared/scripts/run.sh "$1" 2>&1)"
	rc=$?
	ran="$(cat "$RAN" 2>/dev/null | paste -sd' ' -)"
}
passed() { [ "$(jq -r .verdict "$c/.verify-evidence/$1/latest/summary.json" 2>/dev/null)" = PASS ]; }

# 1-3: the bug filed after the sandbox prepare.sh was committed as 100644 and run.sh skipped it without a word.
# expect_stop <label> <domain> <script>: with the script's bit cleared, the run fails, names the file and runs nothing.
expect_stop() {
	local label="$1" domain="$2" f=".claude/skills/verify-sfct-$2/$3"
	chmod -x "$c/$f"
	rm -rf "$c/.verify-evidence/$domain"
	run_domain "$domain"
	chmod +x "$c/$f"
	if [ "$rc" = 0 ]; then bad "$label: expected the run to fail, rc=0, ran: ${ran:-nothing}"
	elif ! grep -qF -- "$f is not executable" <<<"$out"; then bad "$label: output does not name $f as not executable"
	elif [ -n "$ran" ]; then bad "$label: expected nothing to run, ran: $ran"
	elif passed "$domain"; then bad "$label: a PASS was recorded"
	else ok "$label"
	fi
}
expect_stop "1 a prepare.sh that is not executable stops the run before its driver" sandbox prepare.sh
expect_stop "2 a verify.sh that is not executable stops the run" workspace verify.sh
expect_stop "3 a drive.sh that is not executable stops the run" lab drive.sh

# 4: the same domains with every bit set still run each script, prepare.sh first, and pass.
for want in "sandbox:sandbox/prepare.sh sandbox/verify.sh" "workspace:workspace/verify.sh" "lab:lab/drive.sh"; do
	domain="${want%%:*}"
	run_domain "$domain"
	if [ "$rc" = 0 ] && [ "$ran" = "${want#*:}" ] && passed "$domain"; then ok "4 $domain runs ${want#*:} and passes"
	else bad "4 $domain: expected a PASS that ran ${want#*:}, rc=$rc, ran: ${ran:-nothing}"
	fi
done

echo "$((n - fails)) of $n checks passed"
[ "$fails" = 0 ]
