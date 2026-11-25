#!/usr/bin/env bash
# Check that this session has what its agent profile needs before any work starts.
# Usage: preflight.sh [worker|observer]
# Prints PASS, WARN or FAIL per check, then a verdict. Exit 1 when any check FAILs.
# Read-only: it changes nothing and never prints a secret.
profile="${1:-worker}"
fails=0
ok()   { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; fails=$((fails+1)); }
case "$profile" in worker|observer) ;; *) echo "unknown profile '$profile'"; exit 2;; esac

command -v git >/dev/null && ok "git is available" || fail "git is not installed"
[ -f repos/INDEX.md ] && ok "repos/INDEX.md present" || fail "repos/INDEX.md missing"
[ -f pipelines/default.yaml ] && ok "default pipeline present" || fail "pipelines/default.yaml missing"

# Add checks for what your repos need (cluster access, toolchain, mirrors) below.

if [ "$fails" -gt 0 ]; then echo "PREFLIGHT FAILED ($fails failed)"; exit 1; fi
echo "PREFLIGHT OK"
