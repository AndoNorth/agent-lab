#!/usr/bin/env bash
# Lints a PR body (or the `## Validation` section of one) draft against the rules in ../reporting-evidence.md.
# Fails with one `file:line: reason` per hit when the draft points at something a reviewer cannot open or should not see:
#   - a local absolute path (/home/, /tmp/, /Users/, /root/, ~/, file://)
#   - any reference to .verify-evidence
#   - a no-mistakes pipeline attestation marker: a PR body holds exactly one, the pipeline's own, so a section a worker adds never carries one
#   - a GitHub blob, tree or blame link that uses a branch name instead of a 40-character commit SHA
#   - an image that is not an https link
#   - a table row that names a local file (a.png, run.log, ...) outside a link or image
#   - a URL with a query string (anything other than ?raw=true), which can carry client ids or tokens
#   - something that looks like a secret
#   - a body over 65,000 characters (GitHub's limit), with a warning from 60,000
# It cannot see a missing snippet or a paraphrased error, so still read the draft against the table in the playbook.
# With --title, instead lints a PR title: it needs the [#PR,#issue] bracket (or [no-issue]) from pr-format.
# Usage: check-mr-body.sh <body-file>
#        check-mr-body.sh --title "<pr title>"
#        check-mr-body.sh --self-test
set -uo pipefail

# Prints every hit of an extended regex as `line: reason`. Returns 0 when something matched.
hit() { # <file> <regex> <reason>
	grep -nE -- "$2" "$1" | cut -d: -f1 | sed "s|\$|: $3|" | sed "s|^|$1:|" | grep . && return 0
	return 1
}

check() { # <file>
	local f="$1" bad=0 size ws='(^|[[:space:]`"'"'"'(<=:|\[])'
	[ -f "$f" ] || { echo "check-mr-body: $f is not a file" >&2; return 2; }

	hit "$f" "${ws}(/home/|/tmp/|/Users/|/root/|~/)|file://" "local absolute path; paste the content instead, a reviewer cannot open it" && bad=1
	hit "$f" '\.verify-evidence' "reference to the local evidence directory; publish the file and paste or link it" && bad=1

	hit "$f" 'no-mistakes-pipeline-attestation' "pipeline attestation marker; the body holds one, the pipeline's own, so do not paste a generated body" && bad=1

	# blob/tree/blame links must carry a full commit SHA, never a branch name
	grep -noE 'github\.com/[^/ )]+/[^/ )]+/(blob|tree|blame)/[^/ )?#]+' "$f" \
		| awk -v f="$f" -F'[:/]' '{ seg=$NF; if (seg !~ /^[0-9a-f]{40}$/) printf "%s:%s: link pinned to \"%s\", use the full commit SHA of a pushed commit\n", f, $1, seg }' \
		| grep . && bad=1

	hit "$f" '!\[[^]]*\]\((\.|/|[^h])' "image is not an https link; embed it through a published commit-pinned link" && bad=1

	# a file name in a table row is a reference to something local; links and images are the proof
	sed -E 's|!\[[^]]*\]\([^)]*\)||g; s|\]\([^)]*\)||g; s|https?://[^ )>]*||g' "$f" \
		| awk -v f="$f" '/^[[:space:]]*\|/ && /[A-Za-z0-9_-]+\.(png|jpe?g|gif|webp|log|txt|json)([^A-Za-z0-9]|$)/ { printf "%s:%d: table row names a local file as evidence; embed the image or paste the lines\n", f, NR }' \
		| grep . && bad=1

	grep -noE 'https?://[^ )>"'"'"'`]*\?[^ )>"'"'"'`]*' "$f" | grep -v '?raw=true$' \
		| sed "s|^\([0-9]*\):.*|$f:\1: URL with a query string; strip it before pasting|" | grep . && bad=1

	hit "$f" 'ghp_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|AKIA[0-9A-Z]{16}|-----BEGIN [A-Z ]*PRIVATE KEY|eyJ[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{10,}|(CLIENT_SECRET|AUTH_SECRET|client_secret|AIATM_INTEGRATION_KEY|N8N_ENCRYPTION_KEY|N8N_API_KEY|AIATM_GIT_TOKEN|POSTGRES_PASSWORD)[ ]*[=:][ ]*[^ ]{8,}' "looks like a secret; redact it" && bad=1

	size="$(wc -m < "$f")"
	if [ "$size" -gt 65000 ]; then
		echo "$f: $size characters, over GitHub's 65,000 limit; trim the largest blocks with omission markers, the proof stays in the body"; bad=1
	elif [ "$size" -gt 60000 ]; then
		echo "$f: warning: $size characters, close to GitHub's 65,000 limit" >&2
	fi

	[ "$bad" = 0 ] && echo "check-mr-body: $f is clean ($size characters)"
	return "$bad"
}

title_check() { # <title>
	printf '%s\n' "$1" | grep -qE '\[(#[0-9]+,#[0-9]+|no-issue)\]' && { echo "check-mr-body: title has its bracket"; return 0; }
	echo "title: no [#PR,#issue] bracket (or [no-issue]), see pr-format"; return 1
}

self_test() {
	local dir ok=0 sha="0123456789abcdef0123456789abcdef01234567"
	dir="$(mktemp -d)"; trap 'rm -rf "$dir"' RETURN
	expect() { # <name> <expected: pass|fail> <body>
		printf '%s\n' "$3" > "$dir/body.md"
		if check "$dir/body.md" >/dev/null 2>&1; then got=pass; else got=fail; fi
		[ "$got" = "$2" ] && echo "ok   $1" || { echo "FAIL $1: expected $2, got $got"; ok=1; }
	}
	expect "clean draft" pass "Output:
\`\`\`text
7 passed
\`\`\`
![shot](https://github.com/o/r/blob/$sha/fm/x/a.png?raw=true)
[code](https://github.com/o/r/blob/$sha/apps/web/a.ts#L1-L3)"
	expect "home path" fail "see /home/ando/run.log"
	expect "tmp path" fail "log in \`/tmp/x.log\`"
	expect "tilde path" fail "see ~/work/log.txt"
	expect "verify-evidence dir" fail "evidence in .verify-evidence/auth"
	expect "pasted attestation marker" fail "## Validation
<!-- no-mistakes-pipeline-attestation:v1 {\"head_sha\":\"$sha\"} -->"
	expect "branch-pinned blob link" fail "[code](https://github.com/o/r/blob/main/apps/web/a.ts#L1)"
	expect "short sha blob link" fail "[code](https://github.com/o/r/blob/0123456/apps/web/a.ts#L1)"
	expect "relative image" fail "![shot](screenshots/a.png)"
	expect "query string" fail "opened http://localhost:3100/auth?client_id=abc"
	expect "secret" fail "AIATM_INTEGRATION_KEY=supersecretvalue123"
	expect "oversize" fail "$(head -c 66000 /dev/zero | tr '\0' 'a')"
	expect "table names a file" fail "| Scenario | Result | Evidence |
| --- | --- | --- |
| Cancel | pass | pw-run.log and screenshot 15-failed.png |"
	expect "table embeds the proof" pass "| Scenario | Result | Evidence |
| --- | --- | --- |
| Cancel | pass | ![cancel](https://github.com/user-attachments/assets/b89f8d8a) observed \"1 open\" |"
	for t in "feat(web): [#44,#42] fix" "docs(skills): [#46,#45] x" "fix(infra): [no-issue] y"; do
		title_check "$t" >/dev/null && echo "ok   title $t" || { echo "FAIL title $t: expected pass"; ok=1; }
	done
	for t in "fix(web): show a run's new state" "feat(web): [#12] only the issue"; do
		title_check "$t" >/dev/null && { echo "FAIL title $t: expected fail"; ok=1; } || echo "ok   title $t flagged"
	done
	return "$ok"
}

case "${1:-}" in
	--self-test) self_test ;;
	--title) title_check "${2:-}" ;;
	"" | -h | --help) sed -n '2,/^set -uo/p' "$0" | sed '$d' | sed 's/^# \{0,1\}//'; [ -n "${1:-}" ] ;;
	*) check "$1" ;;
esac
