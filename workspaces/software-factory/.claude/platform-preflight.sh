#!/usr/bin/env bash
# This project's toolchain: uv for the Python gates, node and vp for the web gates, docker for the mock stack checks.
# Usage: platform-preflight.sh [worker|observer]. Run by .claude/preflight.sh, which counts the FAIL lines.
# An observer only reads, so a missing tool is a WARN for it.
profile="${1:-worker}"
rc=0
need() { # <command> <what it is for>
	if command -v "$1" >/dev/null 2>&1; then
		printf 'PASS  %s is available (%s)\n' "$1" "$2"
	elif [ "$profile" = worker ]; then
		printf 'FAIL  %s is not installed (%s)\n' "$1" "$2"; rc=1
	else
		printf 'WARN  %s is not installed (%s)\n' "$1" "$2"
	fi
}
need uv "the Python format, lint and test commands"
need node "the web format, test, lint and build commands"
need vp "the web install, which CI does with setup-vp and a run must do before the web commands"
need docker "the mock stack checks"
exit "$rc"
