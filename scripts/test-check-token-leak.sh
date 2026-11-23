#!/usr/bin/env bash
# test-check-token-leak.sh
#
# Tests the logic of check-token-leak.sh with docker and curl replaced by PATH shims: no stack needed.
# Cases: clean (exit 0), a leak in one place (exit 1 naming it, the token never printed), a failing command or a missing
# tool (exit 2).
#
# Usage: ./scripts/test-check-token-leak.sh

set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"

# Shims. LEAK_IN names a place that echoes the token back, FAIL_IN a command that fails.
cat >"$T/bin/curl" <<'SH'
#!/usr/bin/env bash
case " $* " in *" -K "*) cat >/dev/null ;; esac
url="" body=""
while [ $# -gt 0 ]; do
  case "$1" in
    --data-binary) body="${2#@}"; shift ;;
    http*) url="$1" ;;
  esac
  shift
done
case "$url" in *"${FAIL_IN:-NOMATCH}"*) exit 22 ;; esac
leak() { case "$url" in *"${LEAK_IN:-NOMATCH}"*) cat "$STUB/token" ;; esac; }
case "$url" in
  */secrets) jq -r .value "$body" >"$STUB/token"; echo '{"handle":"h1"}' ;;
  */runs/active) echo '[]' ;;
  */actions/approve_plan) : >"$STUB/approved"; echo '{}' ;;
  */actions/*) echo '{}' ;;
  */runs) echo '{"run_id":"run-2-aaaaaaaa"}' ;;
  */trace*) echo '{"entries":[]}'; leak ;;
  */runs/*) if [ -e "$STUB/approved" ]; then echo '{"state":"AWAITING_MR_REVIEW"}'; else echo '{"state":"AWAITING_PLAN_APPROVAL"}'; fi ;;
  */executions*) echo '{"data":[]}'; leak ;;
  */pulls*|*merge_requests*) echo '[]'; leak ;;
  *) echo "unexpected curl $url" >&2; exit 99 ;;
esac
SH
cat >"$T/bin/docker" <<'SH'
#!/usr/bin/env bash
case "$1" in
  ps) case "$*" in
        *project=ticket-agent\ --format*) printf 'ticket-agent-wrapper-1\nticket-agent-agent-runner-1\n' ;;
        *project=temporal\ --format*) echo 'temporal-temporal-1' ;;
      esac ;;
  logs) [ "$2" = "${LEAK_IN:-NOMATCH}" ] && cat "$STUB/token"; echo log line ;;
  inspect) [ "inspect:$2" = "${LEAK_IN:-NOMATCH}" ] && cat "$STUB/token"; echo '[{}]' ;;
  exec) [ "$2:${FAIL_IN:-NOMATCH}" = "temporal-temporal-1:temporal" ] && { echo boom >&2; exit 1; }
        [ "$2" = "${LEAK_IN:-NOMATCH}" ] && cat "$STUB/token"; echo '{}' ;;
esac
SH
chmod +x "$T/bin/curl" "$T/bin/docker"

FAILS=0
# run_case NAME EXPECTED_EXIT [PATTERN_IN_OUTPUT] [VAR=value ...]
run_case() {
  local name="$1" want="$2" pat="$3" rc=0 out
  shift 3
  mkdir -p "$T/stub"
  rm -f "$T/stub/approved" "$T/stub/token"
  out="$(env STUB="$T/stub" PATH="$T/bin:$PATH" N8N_API_KEY=k AIATM_INTEGRATION_KEY=i AIATM_N8N_ENV_FILE=/nonexistent "$@" "$HERE/check-token-leak.sh" 2>&1)" || rc=$?
  if [ "$rc" != "$want" ]; then echo "FAIL $name: exit $rc, wanted $want"; echo "$out"; FAILS=$((FAILS + 1)); return; fi
  if [ -n "$pat" ] && ! grep -q -- "$pat" <<<"$out"; then echo "FAIL $name: output lacks '$pat'"; echo "$out"; FAILS=$((FAILS + 1)); return; fi
  if grep -q 'LEAKCHECK' <<<"$out"; then echo "FAIL $name: the token was printed"; FAILS=$((FAILS + 1)); return; fi
  echo "PASS $name"
}

run_case "clean stack exits 0" 0 "^OK"
run_case "leak in a container log exits 1 naming it" 1 "LEAK: docker logs ticket-agent-agent-runner-1: 1" LEAK_IN=ticket-agent-agent-runner-1
run_case "leak in docker inspect exits 1 naming it" 1 "LEAK: docker inspect ticket-agent-wrapper-1" LEAK_IN=inspect:ticket-agent-wrapper-1
run_case "leak in n8n executions exits 1" 1 "LEAK: n8n executions" LEAK_IN=executions
run_case "leak in the MR body exits 1" 1 "LEAK: merge request body" LEAK_IN=pulls
run_case "leak in the run trace exits 1" 1 "LEAK: wrapper run trace" LEAK_IN=trace
run_case "a failing temporal command exits 2, not 0" 2 "NOT CHECKED: temporal history" FAIL_IN=temporal
run_case "a failing n8n request exits 2, not 0" 2 "NOT CHECKED: n8n executions" FAIL_IN=executions
run_case "no stack containers exits 2" 2 "no stack containers" AIATM_STACK_SUFFIX=-none

mkdir "$T/nodocker"
ln -s "$(command -v jq)" "$T/nodocker/jq"
for tool in bash env git dirname mktemp chmod rm cat head tr grep sed awk seq sleep mkdir printf date; do
  p="$(command -v "$tool" 2>/dev/null || true)"; [ -x "$p" ] && ln -sf "$p" "$T/nodocker/$tool"
done
ln -s "$T/bin/curl" "$T/nodocker/curl"
rc=0
out="$(env STUB="$T/stub" PATH="$T/nodocker" N8N_API_KEY=k AIATM_INTEGRATION_KEY=i AIATM_N8N_ENV_FILE=/nonexistent "$HERE/check-token-leak.sh" 2>&1)" || rc=$?
if [ "$rc" = 2 ] && grep -q "docker is required" <<<"$out"; then echo "PASS missing docker exits 2"; else echo "FAIL missing docker: exit $rc: $out"; FAILS=$((FAILS + 1)); fi

[ "$FAILS" -eq 0 ] && echo "all passed" || { echo "$FAILS failed"; exit 1; }
