#!/usr/bin/env bash
# Intent: the owner keeps their Claude token in a private file and live-pass.sh --claude-token-file starts the run with it, so
# the pass must refuse a file that is not private, has no token line, or is combined with a run that is already started,
# before it touches the sandbox, and must never print the token. The run start itself is proved by the live pass.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fails=0
SECRET="sk-ant-oat01-FILETOKENCheck0123456789"
mk() { printf '%s\n' "$2" >"$T/$1"; chmod "$3" "$T/$1"; }
case_() { # label want-rc want-text args...
  local label="$1" rc want text out
  want="$2" text="$3"; shift 3
  out="$("$HERE/live-pass.sh" "$@" 2>&1)"; rc=$?
  if [ "$rc" != "$want" ] || ! grep -qF -- "$text" <<<"$out" || grep -qF -- "$SECRET" <<<"$out"; then
    fails=$((fails + 1)); echo "FAIL $label: rc=$rc"; sed 's/^/     | /' <<<"$out" | head -5
  else echo "PASS $label"; fi
}
mk open.env "CLAUDE_SUB_TOKEN=$SECRET" 644
mk blank.env "SOMETHING_ELSE=$SECRET" 600
mk good.env "CLAUDE_SUB_TOKEN=$SECRET" 600
case_ "a token file others can read is refused" 2 "must be mode 600" --stand-in --claude-token-file "$T/open.env"
case_ "a file with no token line is refused" 2 "has no CLAUDE_SUB_TOKEN= line" --stand-in --claude-token-file "$T/blank.env"
case_ "a missing file is refused" 2 "no token file at" --stand-in --claude-token-file "$T/none.env"
case_ "a token file and a started run together are refused" 2 "use one of them" --stand-in --run run-1-aaaaaaaa --claude-token-file "$T/good.env"
case_ "a token file without --stand-in is refused" 2 "belong to --stand-in" --claude-token-file "$T/good.env"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
