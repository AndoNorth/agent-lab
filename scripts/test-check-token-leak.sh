#!/usr/bin/env bash
# test-check-token-leak.sh
#
# Tests the logic of check-token-leak.sh with docker and curl replaced by PATH shims: no stack needed.
# Cases: clean (exit 0), a leak in one place (exit 1 naming it, the token never printed), a failing command or a missing
# tool (exit 2), each for a run the check starts with a fake token and for a run it is pointed at with --run, whose token
# the check reads by redeeming the run's handle (RUN_MODE=1 makes the shims answer as a run already at its MR gate).
#
# Usage: ./scripts/test-check-token-leak.sh

set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT
mkdir "$T/bin"

# Shims. LEAK_IN=<key> makes one place echo the token back, FAIL_IN=<substring> makes one command fail.
cat >"$T/bin/curl" <<'SH'
#!/usr/bin/env bash
echo "$*" >>"$STUB/../argv-all"
all=" $* "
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
leak() { { [ "${LEAK_IN:-}" = "$1" ] || { [ -e "$STUB/merged" ] && [ "${LEAK_IN:-}" = "$1-after" ]; }; } && cat "$STUB/token" || true; }
case "$url" in
  */webhook/profile) if [ -n "${LIVE_PROFILE:-}" ]; then echo '{"profile":"live"}'; else echo '{}'; fi ;;
  # The real GitHub, read through scripts/lib/sandbox.sh, which asks for the status after the body (-w) and pages to an empty list.
  *api.github.com/repos/*/pulls*|*api.github.com/repos/*/issues/2/comments*)
    if [[ "$url" == *"page=1" ]]; then
      case "$url" in
        *pulls*) printf '[{"head":{"ref":"agent/2-aaaaaaaa"},"body":"%s"}]' "$(leak ghpulls)" ;;
        *) printf '[{"body":"%s"}]' "$(leak ghcomments)" ;;
      esac
    else printf '[]'; fi
    printf '\n200' ;;
  */redeem) printf '%s' "$RUN_TOKEN" >"$STUB/token"; printf '{"value":"%s"}\n' "$RUN_TOKEN" ;;
  */secrets/*)
    if [ -n "${HANDLE_REVOKED_LATE:-}" ] && [ -e "$STUB/merged" ] && [ ! -e "$STUB/late" ]; then : >"$STUB/late"; printf '200'
    elif [ -e "$STUB/merged" ] && [ -z "${HANDLE_LIVE:-}" ]; then printf '404'; exit 22
    elif [[ "$all" == *" -w "* ]]; then printf '200'
    elif [ -n "${NOT_REDEEMED:-}" ]; then echo '{"uses_left":20,"expires_in_s":3000}'
    elif [ -n "${NO_USES:-}" ]; then echo '{"uses_left":0,"expires_in_s":3000}'
    else echo '{"uses_left":18,"expires_in_s":3000}'; fi ;;
  */secrets) jq -r .value "$body" >"$STUB/token"; echo '{"handle":"h1"}' ;;
  */runs/active) echo '[]' ;;
  */actions/approve_plan) : >"$STUB/approved"; echo '{}' ;;
  */actions/approve_mr) : >"$STUB/merged"; echo '{}' ;;
  */actions/cancel) : >"$STUB/cancelled"; echo '{}' ;;
  */actions/*) echo '{}' ;;
  */runs) echo '{"run_id":"run-2-aaaaaaaa"}' ;;
  */trace*)
    if [ -n "${EMPTY_TRACE:-}" ]; then echo '{"entries":[]}'; else echo "{\"entries\":[{\"t\":1,\"note\":\"$(leak trace)\"}]}"; fi
    [[ "$url" != *step=plan* ]] || leak plantrace ;;
  */runs/*)
    if [ -n "${RUN_FAILS:-}" ]; then echo '{"run_id":"run-2-aaaaaaaa","state":"FAILED","steps":[]}'
    elif [ -n "${RUN_MODE:-}" ]; then
      state="${RUN_STATE:-AWAITING_MR_REVIEW}"; [ ! -e "$STUB/merged" ] || state=COMPLETED
      echo "{\"run_id\":\"run-2-aaaaaaaa\",\"state\":\"$state\",\"ticket\":{\"id\":\"2\"},\"mr\":{\"branch\":\"agent/2-aaaaaaaa\"},\"steps\":[{\"step\":\"plan\",\"iteration\":1},{\"step\":\"implement\",\"iteration\":1}],\"note\":\"$(leak runview)\"}"
    elif [ -e "$STUB/approved" ]; then
      steps='[{"step":"implement"}]'; [ -n "${NO_IMPLEMENT:-}" ] && steps='[]'
      echo "{\"run_id\":\"run-2-aaaaaaaa\",\"state\":\"AWAITING_MR_REVIEW\",\"steps\":$steps,\"note\":\"$(leak runview)\"}"
    else echo '{"run_id":"run-2-aaaaaaaa","state":"AWAITING_PLAN_APPROVAL","steps":[]}'; fi ;;
  *executions*)
    if [ -n "${PAGED:-}" ] && [[ "$url" != *cursor=* ]]; then echo '{"data":[{"id":"1","run":"run-2-aaaaaaaa","branch":"agent/2-aaaaaaaa"}],"nextCursor":"c2"}'
    elif [ -n "${PAGED:-}" ]; then echo '{"data":[{"id":"2"}]}'; leak executions2
    elif [ -n "${NO_EXECUTIONS:-}" ]; then echo '{"data":[]}'
    else echo '{"data":[{"id":"1","run":"run-2-aaaaaaaa","branch":"agent/2-aaaaaaaa"}]}'; leak executions; fi ;;
  */issues/2/comments*) echo '[]'; leak comments ;;
  *pulls*|*merge_requests*)
    if [[ "$url" == *"page=1" && -z "${NO_MR:-}" ]]; then echo '[{"head":{"ref":"agent/2-aaaaaaaa"},"source_branch":"agent/2-aaaaaaaa"}]'; leak pulls; else echo '[]'; fi ;;
  *) echo "unexpected curl $url" >&2; exit 99 ;;
esac
SH
cat >"$T/bin/docker" <<'SH'
#!/usr/bin/env bash
case "$1" in
  ps) case "$*" in
        *project=ticket-agent\ --format*) printf 'ticket-agent-wrapper-1\nticket-agent-agent-runner-1\n'; [ -z "${DISPATCH:-}" ] || echo 'ticket-agent-dispatch-host-1' ;;
        *project=temporal\ --format*) echo 'temporal-temporal-1' ;;
      esac ;;
  logs) [ "${LEAK_IN:-}" = "logs:$2" ] && cat "$STUB/token"
        [ -n "${EMPTY_LOGS:-}" ] || { [ -n "${LOG_NO_JOB:-}" ] && echo log line || echo "GET /jobs/run-2-aaaaaaaa-implement-1 200"; } ;;
  inspect) [ "${LEAK_IN:-}" = "inspect:$2" ] && cat "$STUB/token"; echo "[{\"Name\":\"/$2\"}]" ;;
  exec) case "$2" in
          temporal-temporal-1)
            [ "${FAIL_IN:-}" = temporal ] && { echo boom >&2; exit 1; }
            input='{"ticket_id":"2","secret_handle":"h1"}'; [ -z "${NO_HANDLE:-}" ] || input='{"ticket_id":"2"}'
            echo "{\"workflowId\":\"run-2-aaaaaaaa\",\"events\":[{\"workflowExecutionStartedEventAttributes\":{\"input\":{\"payloads\":[{\"data\":\"$(printf '%s' "$input" | base64 -w0)\"}]}}}]}"
            [ "${LEAK_IN:-}" = temporal ] && cat "$STUB/token"
            case "${LEAK_IN:-}" in temporal64:*)
              k="${LEAK_IN#temporal64:}"; pre="$(head -c "$k" <<<"abcdef")"
              printf '{"payload":"%s"}\n' "$(printf '%s%s%s' "$pre" "$(cat "$STUB/token")" "tail-bytes-$k" | base64 -w0)" ;; esac ;;
          ticket-agent-dispatch-host-1)
            [ -n "${NO_REFLOG:-}" ] || echo "commit (initial): workspace template copy"; [ "${LEAK_IN:-}" = dispatch ] && cat "$STUB/token"; true ;;
          *) echo /jobs/run-2-aaaaaaaa-implement-1/state.json; [ "${LEAK_IN:-}" = jobs ] && cat "$STUB/token"
             true ;;
        esac ;;
esac
exit 0
SH
chmod +x "$T/bin/curl" "$T/bin/docker"

FAILS=0
: >"$T/argv-all"
# The token the shimmed wrapper redeems a --run handle to. A fake-token run's token comes from the check itself.
RUN_TOKEN="sk-ant-oat01-LEAKCHECKrunmode$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 16 || true)"
# run_case NAME EXPECTED_EXIT [PATTERN_IN_OUTPUT] [VAR=value ...] [ARGS="<arguments of the check>"] [NO_CANCEL=1]
run_case() {
  local name="$1" want="$2" pat="$3" rc=0 out a no_cancel=false envs=() args=()
  shift 3
  for a in "$@"; do
    case "$a" in
      ARGS=*) read -r -a args <<<"${a#ARGS=}" ;;
      NO_CANCEL=1) no_cancel=true ;;
      *) envs+=("$a") ;;
    esac
  done
  mkdir -p "$T/stub"
  rm -f "$T/stub/approved" "$T/stub/merged" "$T/stub/cancelled" "$T/stub/token"
  out="$(env STUB="$T/stub" PATH="$T/bin:$PATH" N8N_API_KEY=k SFCT_INTEGRATION_KEY=i SFCT_N8N_ENV_FILE=/nonexistent RUN_TOKEN="$RUN_TOKEN" "${envs[@]}" "$HERE/check-token-leak.sh" "${args[@]}" 2>&1)" || rc=$?
  if [ "$rc" != "$want" ]; then echo "FAIL $name: exit $rc, wanted $want"; echo "$out"; FAILS=$((FAILS + 1)); return; fi
  if [ -n "$pat" ] && ! grep -q -- "$pat" <<<"$out"; then echo "FAIL $name: output lacks '$pat'"; echo "$out"; FAILS=$((FAILS + 1)); return; fi
  if grep -q 'LEAKCHECK' <<<"$out"; then echo "FAIL $name: the token was printed"; FAILS=$((FAILS + 1)); return; fi
  if $no_cancel && [ -e "$T/stub/cancelled" ]; then echo "FAIL $name: the check cancelled a run it did not start"; FAILS=$((FAILS + 1)); return; fi
  echo "PASS $name"
}

run_case "clean stack exits 0" 0 "^OK"
run_case "leak in a runner log exits 1 naming it" 1 "LEAK: docker logs ticket-agent-agent-runner-1: 1" LEAK_IN=logs:ticket-agent-agent-runner-1
run_case "leak in a non-runner container log exits 1" 1 "LEAK: docker logs ticket-agent-wrapper-1" LEAK_IN=logs:ticket-agent-wrapper-1
run_case "a clean stand-in dispatch host exits 0" 0 "^OK" DISPATCH=1
run_case "leak in the dispatch host's files exits 1 naming it" 1 "LEAK: dispatch host files: 1" DISPATCH=1 LEAK_IN=dispatch
run_case "a dispatch host without its reflog exits 2" 2 "NOT CHECKED: dispatch host files (output lacks" DISPATCH=1 NO_REFLOG=1
run_case "leak in docker inspect exits 1 naming it" 1 "LEAK: docker inspect ticket-agent-wrapper-1" LEAK_IN=inspect:ticket-agent-wrapper-1
run_case "leak in n8n executions exits 1" 1 "LEAK: n8n executions" LEAK_IN=executions
run_case "leak on the second page of n8n executions exits 1" 1 "LEAK: n8n executions" LEAK_IN=executions2 PAGED=1
run_case "leak in the MR body exits 1" 1 "LEAK: merge request body (mock github)" LEAK_IN=pulls
run_case "leak in the gitlab MR body exits 1" 1 "LEAK: merge request body (mock gitlab)" LEAK_IN=pulls SFCT_CODEHOST_BACKEND=gitlab
run_case "leak in the run trace exits 1" 1 "LEAK: wrapper run trace" LEAK_IN=trace
run_case "leak in the wrapper run view exits 1" 1 "LEAK: wrapper run view" LEAK_IN=runview
run_case "leak in temporal history exits 1" 1 "LEAK: temporal history for run run-2-aaaaaaaa" LEAK_IN=temporal
for k in 0 1 2; do
  run_case "a base64 token with bytes on both sides, alignment $k, exits 1" 1 "LEAK: temporal history" LEAK_IN=temporal64:$k
done
run_case "a handle that was never redeemed exits 2" 2 "never redeemed" NOT_REDEEMED=1
run_case "an empty run trace exits 2" 2 "NOT CHECKED: wrapper run trace" EMPTY_TRACE=1
run_case "a runner log without this run's job id exits 2" 2 "NOT CHECKED: docker logs ticket-agent-agent-runner-1" LOG_NO_JOB=1
run_case "n8n unreachable falls back to the wrapper and reports n8n as NOT CHECKED, exit 2" 2 "NOT CHECKED: n8n executions (n8n is not reachable" FAIL_IN=webhook/profile
run_case "leak in the runner jobs volume exits 1" 1 "LEAK: runner jobs volume" LEAK_IN=jobs
run_case "a failing temporal command exits 2, not 0" 2 "NOT CHECKED: temporal history" FAIL_IN=temporal
run_case "a failing n8n request exits 2, not 0" 2 "NOT CHECKED: n8n executions" FAIL_IN=executions
run_case "a leak plus an unchecked place exits 2 and still names the leak" 2 "LEAK: n8n executions" LEAK_IN=executions FAIL_IN=temporal
run_case "no executions for the run exits 2" 2 "NOT CHECKED: n8n executions" NO_EXECUTIONS=1
run_case "empty runner log exits 2" 2 "NOT CHECKED: docker logs ticket-agent-agent-runner-1 (output lacks" EMPTY_LOGS=1
run_case "no MR for the run exits 2" 2 "NOT CHECKED: merge request body" NO_MR=1
run_case "a run without an implement step exits 2" 2 "no implement step" NO_IMPLEMENT=1
run_case "a run that fails exits 2 at once" 2 "ended in FAILED" RUN_FAILS=1
run_case "no stack containers exits 2" 2 "no stack containers" SFCT_STACK_SUFFIX=-none
run_case "leak in the ticket comments exits 1" 1 "LEAK: ticket comments (mock github issue 2)" LEAK_IN=comments
run_case "a tracker with no mock comments exits 2" 2 "NOT CHECKED: ticket comments (tracker backend jira" SFCT_TRACKER_BACKEND=jira
run_case "an unknown argument exits 2" 2 "unknown argument --nope" ARGS=--nope
run_case "--finish without --run exits 2" 2 "--finish needs --run" ARGS=--finish

# --run: a run already at its MR gate, whose token only the run's own handle gives. The check starts no run and never
# cancels the run it was pointed at.
run_case "--run on a clean run at its MR gate exits 0 and leaves the run alone" 0 "^OK: run run-2-aaaaaaaa's token is absent" RUN_MODE=1 NO_CANCEL=1 ARGS="--run run-2-aaaaaaaa"
run_case "--run redeems one use of the run's handle" 0 "redeemed one use of its handle (17 left)" RUN_MODE=1 ARGS="--run run-2-aaaaaaaa"
run_case "--run: a leak only in the plan session's trace exits 1" 1 "LEAK: at the MR gate: wrapper run trace" RUN_MODE=1 LEAK_IN=plantrace ARGS="--run run-2-aaaaaaaa"
run_case "--run: a leak in the dispatch host's files exits 1 naming the phase, and leaves the run alone" 1 "LEAK: at the MR gate: dispatch host files: 1" RUN_MODE=1 DISPATCH=1 LEAK_IN=dispatch NO_CANCEL=1 ARGS="--run run-2-aaaaaaaa"
run_case "--run: a leak in the run trace exits 1" 1 "LEAK: at the MR gate: wrapper run trace" RUN_MODE=1 LEAK_IN=trace ARGS="--run run-2-aaaaaaaa"
run_case "--run on a run past its MR gate exits 2" 2 "is COMPLETED, not at its MR gate" RUN_MODE=1 RUN_STATE=COMPLETED ARGS="--run run-2-aaaaaaaa"
run_case "--run on a run still at its plan gate exits 2" 2 "is AWAITING_PLAN_APPROVAL, not at its MR gate" RUN_MODE=1 RUN_STATE=AWAITING_PLAN_APPROVAL ARGS="--run run-2-aaaaaaaa"
run_case "--run on a run started without a handle exits 2" 2 "started without a secret handle" RUN_MODE=1 NO_HANDLE=1 ARGS="--run run-2-aaaaaaaa"
run_case "--run on a handle with no use left exits 2" 2 "has no use left to redeem" RUN_MODE=1 NO_USES=1 ARGS="--run run-2-aaaaaaaa"
run_case "--run --finish on a clean run searches again after it completes, exit 0" 0 "checked: after the run completed: merge request body" RUN_MODE=1 ARGS="--run run-2-aaaaaaaa --finish"
run_case "--run --finish checks the handle is revoked" 0 "the handle is revoked now the run has completed" RUN_MODE=1 ARGS="--run run-2-aaaaaaaa --finish"
run_case "--run --finish: a leak only after completion exits 1 naming the phase" 1 "LEAK: after the run completed: ticket comments (mock github issue 2): 1" RUN_MODE=1 LEAK_IN=comments-after ARGS="--run run-2-aaaaaaaa --finish"
run_case "--run --finish: a handle that still answers after completion exits 1" 1 "LEAK: the run's handle still answers (200)" RUN_MODE=1 HANDLE_LIVE=1 SFCT_HANDLE_WAIT_S=2 ARGS="--run run-2-aaaaaaaa --finish"
# Seen on the live pass: the run was COMPLETED a moment before its workflow revoked the handle.
run_case "--run --finish: a handle revoked a moment after completion is not a leak" 0 "the handle is revoked now the run has completed" RUN_MODE=1 HANDLE_REVOKED_LATE=1 ARGS="--run run-2-aaaaaaaa --finish"

# The live profile reads the real repo's pull requests and ticket comments, with the sandbox token, instead of the mock's.
run_case "live: a clean run reads GitHub's pull requests and ticket comments, exit 0" 0 "checked: at the MR gate: ticket comments (GitHub issue 2)" LIVE_PROFILE=1 SFCT_GIT_TOKEN=ghp_notarealtoken RUN_MODE=1 ARGS="--run run-2-aaaaaaaa"
run_case "live: the pull request bodies are read from GitHub, not the mock" 0 "checked: at the MR gate: pull request bodies (GitHub)" LIVE_PROFILE=1 SFCT_GIT_TOKEN=ghp_notarealtoken RUN_MODE=1 ARGS="--run run-2-aaaaaaaa"
run_case "live: a leak in a pull request body exits 1 naming GitHub" 1 "LEAK: at the MR gate: pull request bodies (GitHub): 1" LIVE_PROFILE=1 SFCT_GIT_TOKEN=ghp_notarealtoken RUN_MODE=1 LEAK_IN=ghpulls ARGS="--run run-2-aaaaaaaa"
run_case "live: a leak in the ticket's comments exits 1 naming GitHub" 1 "LEAK: at the MR gate: ticket comments (GitHub issue 2): 1" LIVE_PROFILE=1 SFCT_GIT_TOKEN=ghp_notarealtoken RUN_MODE=1 LEAK_IN=ghcomments ARGS="--run run-2-aaaaaaaa"
run_case "live: a code host that is not GitHub is NOT CHECKED, exit 2" 2 "NOT CHECKED: merge request body (live code host backend gitlab is not read)" LIVE_PROFILE=1 SFCT_GIT_TOKEN=ghp_notarealtoken SFCT_CODEHOST_BACKEND=gitlab RUN_MODE=1 ARGS="--run run-2-aaaaaaaa"
run_case "live: a fake token run is refused, exit 2" 2 "on the live profile only --run" LIVE_PROFILE=1

# Base64 patterns match whatever bytes surround the token, at every alignment.
source "$HERE/lib/leak-patterns.sh"
tok="sk-ant-oat01-LEAKCHECKAbCdEf0123456789xyzQ"
token_patterns "$tok" >"$T/patterns"
n=0 bad=0
for p in 0 1 2 3 4 5 6 7; do
  for sfx in 0 1 2 3 4 5 6 7; do
    pre="$(head -c "$p" <<<"{\"key\":\"value\",\"x\":")"
    post="$(head -c "$sfx" <<<"}]},tail-of-json")"
    enc="$(printf '%s%s%s' "$pre" "$tok" "$post" | base64 -w0)"
    n=$((n + 1))
    printf '%s' "$enc" | grep -q -F -f "$T/patterns" || { echo "FAIL base64 embedding prefix $p suffix $sfx not matched"; bad=$((bad + 1)); }
  done
done
[ "$bad" -eq 0 ] && echo "PASS base64 patterns matched all $n embeddings" || FAILS=$((FAILS + bad))

# The token must never be in curl's argv.
if grep -q LEAKCHECK "$T/argv-all"; then echo "FAIL curl argv held the token"; FAILS=$((FAILS + 1)); else echo "PASS curl argv never held the token"; fi

mkdir "$T/nodocker"
ln -s "$(command -v jq)" "$T/nodocker/jq"
for tool in bash env git dirname mktemp chmod rm cat head tr grep sed awk seq sleep mkdir printf date; do
  p="$(command -v "$tool" 2>/dev/null || true)"; [ -x "$p" ] && ln -sf "$p" "$T/nodocker/$tool"
done
ln -s "$T/bin/curl" "$T/nodocker/curl"
rc=0
out="$(env STUB="$T/stub" PATH="$T/nodocker" N8N_API_KEY=k SFCT_INTEGRATION_KEY=i SFCT_N8N_ENV_FILE=/nonexistent "$HERE/check-token-leak.sh" 2>&1)" || rc=$?
if [ "$rc" = 2 ] && grep -q "docker is required" <<<"$out"; then echo "PASS missing docker exits 2"; else echo "FAIL missing docker: exit $rc: $out"; FAILS=$((FAILS + 1)); fi

[ "$FAILS" -eq 0 ] && echo "all passed" || { echo "$FAILS failed"; exit 1; }
