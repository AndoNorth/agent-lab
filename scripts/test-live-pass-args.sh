#!/usr/bin/env bash
# Intent: the owner keeps their Claude token in a private file and live-pass.sh --claude-token-file starts the run with it,
# so the pass must refuse a file that is not private, has no token line, or is combined with a run that is already started,
# before it touches the sandbox, and must never print the token. The run start itself is proved by the live pass.
# It runs a copy of live-pass.sh beside stubs that record a call and fail, because a guard that regressed would otherwise
# carry on into the real sandbox reset and a run on the real ticket. Each case is then run with its guard removed, which
# must reach a stub.
set -uo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
fails=0
SECRET="sk-ant-oat01-FILETOKENCheck0123456789"
mkdir -p "$T/scripts/lib"
for s in reset-sandbox.sh stack.sh ollama-private.sh verify-sandbox.sh check-live.sh check-token-leak.sh; do
  printf '#!/usr/bin/env bash\necho "$0" >>"%s/ran"\nexit 1\n' "$T" >"$T/scripts/$s"
  chmod +x "$T/scripts/$s"
done
printf 'n8n_load_config() { echo n8n_load_config >>"%s/ran"; }\n' "$T" >"$T/scripts/lib/n8n.sh"
mk() { printf '%s\n' "$2" >"$T/$1"; chmod "$3" "$T/$1"; }
mk open.env "CLAUDE_SUB_TOKEN=$SECRET" 644
mk blank.env "SOMETHING_ELSE=$SECRET" 600
mk good.env "CLAUDE_SUB_TOKEN=$SECRET" 600

# case_ LABEL WANT-TEXT GUARD-TEXT ARGS...: the copy refuses with WANT-TEXT and touches no stub; with the line holding
# GUARD-TEXT removed the copy no longer gives that refusal, or a stub ran.
case_() {
  local label="$1" text="$2" guard="$3" out rc
  shift 3
  cp "$HERE/live-pass.sh" "$T/scripts/live-pass.sh"
  rm -f "$T/ran"
  out="$(cd "$T" && SFCT_STACK_SUFFIX=-t "$T/scripts/live-pass.sh" "$@" 2>&1)"; rc=$?
  if [ "$rc" != 2 ] || ! grep -qF -- "$text" <<<"$out" || [ -e "$T/ran" ] || grep -qF -- "$SECRET" <<<"$out"; then
    fails=$((fails + 1)); echo "FAIL $label: rc=$rc"; sed 's/^/     | /' <<<"$out" | head -5; return
  fi
  cp "$HERE/live-pass.sh" "$T/scripts/live-pass.sh"
  sed -i -E "s/ \\|\\| \\{ echo \"[^\"]*$guard[^\"]*\" >&2; exit 2; \\}//" "$T/scripts/live-pass.sh"
  rm -f "$T/ran"
  out="$(cd "$T" && SFCT_STACK_SUFFIX=-t "$T/scripts/live-pass.sh" "$@" 2>&1)"
  if [ -e "$T/ran" ] || ! grep -qF -- "$text" <<<"$out"; then echo "PASS $label"
  else fails=$((fails + 1)); echo "FAIL $label: removing its guard changed nothing"; fi
}
case_ "a token file others can read is refused" "must be mode 600" "must be mode 600" --stand-in --claude-token-file "$T/open.env"
case_ "a file with no token line is refused" "has no CLAUDE_SUB_TOKEN= line" "has no CLAUDE_SUB_TOKEN= line" --stand-in --claude-token-file "$T/blank.env"
case_ "a missing file is refused" "no token file at" "no token file at" --stand-in --claude-token-file "$T/none.env"
case_ "a token file and a started run together are refused" "use one of them" "use one of them" --stand-in --run run-1-aaaaaaaa --claude-token-file "$T/good.env"
case_ "a token file without --stand-in is refused" "belong to --stand-in" "belong to --stand-in" --claude-token-file "$T/good.env"
[ "$fails" = 0 ] && echo "all passed" || { echo "$fails failed"; exit 1; }
