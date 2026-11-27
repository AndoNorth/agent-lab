#!/usr/bin/env bash
# Check that this session has what its agent profile needs before any work starts.
# Usage: preflight.sh [worker|observer]
# Prints PASS, WARN or FAIL per check, then a verdict. Exit 1 when any check FAILs.
# Read-only: it changes nothing and never prints a secret.
# A platform adds its own checks in .claude/platform-preflight.sh, which runs after the generic ones. See README.md.
profile="${1:-worker}"
fails=0
ok()   { printf 'PASS  %s\n' "$*"; }
fail() { printf 'FAIL  %s\n' "$*"; fails=$((fails+1)); }
case "$profile" in worker|observer) ;; *) echo "unknown profile '$profile'"; exit 2;; esac

command -v git >/dev/null && ok "git is available" || fail "git is not installed"
[ -f repos/INDEX.md ] && ok "repos/INDEX.md present" || fail "repos/INDEX.md missing"
[ -f pipelines/default.yaml ] && ok "default pipeline present" || fail "pipelines/default.yaml missing"

command -v jq >/dev/null && ok "jq is available (the command guard needs it)" || fail "jq is not installed, the command guard would let every command through"
if [ -x .claude/hooks/deny-dangerous.sh ]; then
  [ "$(printf '%s' '{"tool_input":{"command":"sudo true"}}' | .claude/hooks/deny-dangerous.sh >/dev/null 2>&1; echo $?)" = 2 ] \
    && ok "command guard blocks a denied command" || fail "command guard did not block a denied command"
else
  fail ".claude/hooks/deny-dangerous.sh missing or not executable"
fi

# The platform layer: checks for what this deployment's repos need (cluster access, toolchain, mirrors). It is a
# separate script so the generic checks above stay identical to the template. It gets the profile as its argument,
# prints PASS, WARN or FAIL lines like these, and exits non-zero when it fails.
if [ -e .claude/platform-preflight.sh ]; then
  if [ ! -x .claude/platform-preflight.sh ]; then
    fail ".claude/platform-preflight.sh is not executable"
  else
    out="$(.claude/platform-preflight.sh "$profile" 2>&1)"; rc=$?
    [ -z "$out" ] || printf '%s\n' "$out"
    failed="$(printf '%s\n' "$out" | grep -c '^FAIL ')"
    fails=$((fails+failed))
    if [ "$rc" -ne 0 ] && [ "$failed" -eq 0 ]; then fail "the platform checks exited with status $rc and printed no FAIL line"; fi
  fi
fi

if [ "$fails" -gt 0 ]; then echo "PREFLIGHT FAILED ($fails failed)"; exit 1; fi
echo "PREFLIGHT OK"
