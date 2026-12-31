#!/usr/bin/env bash
# check-token-leak.sh
#
# Looks for a per-run Claude token in every place it must never be: Temporal history of the run, n8n executions, the logs
# and `docker inspect` of every stack container, the wrapper's run view and traces, the runner's job state and traces on
# its volume, the files of the stand-in dispatch host when the stack has one, the merge request body on the code host,
# and the ticket's comments on the GitHub tracker. On the mock profile those two are read from the mock service. On the live
# profile with GitHub they are read from the real repo (SFCT_GITHUB_REPO) with the sandbox token, which only --run takes: a
# fake token is refused there, because a real claude cannot use it and the run would write to a real repo for nothing.
#
# Usage:
#   check-token-leak.sh                     starts one run with a fake token (sk-ant-oat01-LEAKCHECK<random>) through the
#                                           wrapper's secret store, lets it reach the MR gate, searches, then cancels it
#   check-token-leak.sh --run ID [--finish] searches run ID, which is already at its MR gate, such as a run a person started
#                                           with their own token: a real claude refuses a fake one. It starts no run and
#                                           makes no token. It reads the run's secret handle from the run's Temporal history
#                                           and redeems one use of it into a private folder, which needs the run at its MR
#                                           gate, because the handle is revoked when the run ends. --finish then approves
#                                           the merge request, waits for the run to complete, checks that the handle no
#                                           longer answers, and searches every place again
#
# Needs the stack up: ./scripts/stack.sh mock up, or the live profile on the stand-in host (scripts/live-pass.sh --stand-in).
# The merge request and comment checks read the mock GitHub or GitLab, or on the live profile the real GitHub; a live GitLab
# is not read and is reported as NOT CHECKED.
# The fake-token run starts through the n8n webhooks when n8n answers. The leak search covers the token and its base64
# forms, whatever bytes surround them. The fake-token run is cancelled after the search, so a leak that only the cancel
# path causes is not covered.
# Exit 0: absent everywhere. Exit 1: found, naming each place with a count (the token and its surroundings are never
# printed), or a handle that still answers after its run completed. Exit 2: setup error, or a place that could not be
# checked ("NOT CHECKED: <reason>").
#
# Environment: SFCT_STACK_SUFFIX (isolated copy), SFCT_WRAPPER_PORT (8100), SFCT_N8N_URL, SFCT_MOCK_ADMIN_DIRECT_URL,
# SFCT_INTEGRATION_KEY and N8N_API_KEY (or the files scripts/lib/n8n.sh reads), SFCT_CODEHOST_BACKEND (github|gitlab),
# SFCT_TRACKER_BACKEND (github|file|jira). On the mock profile the local code host's merge request records and the file tracker's
# ticket file are read from the local-backend container.

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"

RUN_ARG="" FINISH=false
while [ $# -gt 0 ]; do
  case "$1" in
    --run) [ -n "${2:-}" ] || { echo "setup error: --run needs a run id" >&2; exit 2; }; RUN_ARG="$2"; shift ;;
    --finish) FINISH=true ;;
    *) echo "setup error: unknown argument $1 (--run ID [--finish])" >&2; exit 2 ;;
  esac
  shift
done
[ -n "$RUN_ARG" ] || ! $FINISH || { echo "setup error: --finish needs --run" >&2; exit 2; }

for c in docker curl jq; do
  command -v "$c" >/dev/null || { echo "setup error: $c is required" >&2; exit 2; }
done
n8n_load_config
[ -n "$SFCT_INTEGRATION_KEY" ] || { echo "setup error: SFCT_INTEGRATION_KEY not found" >&2; exit 2; }

SUFFIX="${SFCT_STACK_SUFFIX:-}"
WRAPPER="http://localhost:${SFCT_WRAPPER_PORT:-8100}"
MOCK="${SFCT_MOCK_ADMIN_DIRECT_URL%/_admin}"
CODEHOST="${SFCT_CODEHOST_BACKEND:-github}"
TRACKER="${SFCT_TRACKER_BACKEND:-github}"
TICKET_ID=2
# The live profile's code host and tracker are real, so their pages are read from there, with the sandbox token.
LIVE=false
[ "$(curl -s -m 10 "$SFCT_N8N_URL/webhook/profile" 2>/dev/null | jq -r '.profile // empty' 2>/dev/null)" != live ] || LIVE=true
[ "$LIVE" = false ] || [ -n "$RUN_ARG" ] || { echo "setup error: on the live profile only --run ID is accepted: a fake token cannot start a real claude" >&2; exit 2; }
WORK="$(mktemp -d)"
chmod 700 "$WORK"
umask 077
RUN_ID=""
# Only a run this script started is ever cancelled: a run named with --run belongs to whoever started it.
OWN_RUN=false
PHASE=""
LEAKS=()
UNCHECKED=()
# Search patterns: the token and its base64 forms at the three byte alignments (a payload may carry it encoded).
source "$(dirname "${BASH_SOURCE[0]}")/lib/leak-patterns.sh"

if [ -z "$RUN_ARG" ]; then
  # The token goes to files and stdin only, never to argv.
  LEAK_TOKEN="sk-ant-oat01-LEAKCHECK$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24 || true)"
  export LEAK_TOKEN
  token_patterns "$LEAK_TOKEN" >"$WORK/token"
  unset LEAK_TOKEN
fi

# curl with the key on stdin as a config, so it is not in argv. Extra curl args follow, a body comes from $WORK/body.
wcurl() { printf 'header = "X-Integration-Key: %s"\n' "$SFCT_INTEGRATION_KEY" | curl -fsS -m 30 -K - "$@"; }

cancel_run() {
  [ -n "$RUN_ID" ] && $OWN_RUN || return 0
  printf '{}' >"$WORK/body"
  wcurl -X POST "$WRAPPER/runs/$RUN_ID/actions/cancel" -H 'Content-Type: application/json' --data-binary @"$WORK/body" >/dev/null 2>&1 || true
}
cleanup() { cancel_run; rm -rf "$WORK"; }
trap cleanup EXIT

# place NAME CONTROL CMD...  runs CMD and counts lines holding the token. A failing CMD, or output without the fixed
# string CONTROL (a known value that must be there; "" means any non-empty output, "-" no requirement), is NOT CHECKED, never a pass.
place() {
  local name="$1" control="$2" n
  shift 2
  if ! "$@" >"$WORK/out" 2>"$WORK/err"; then
    UNCHECKED+=("$name ($(head -c 120 "$WORK/err" | tr '\n' ' '))")
    return 0
  fi
  if [ -z "$control" ] && [ ! -s "$WORK/out" ]; then
    UNCHECKED+=("$name (empty output)")
    return 0
  fi
  if [ -n "$control" ] && [ "$control" != "-" ] && ! grep -q -F -- "$control" "$WORK/out"; then
    UNCHECKED+=("$name (output lacks the expected $control, so it is not the place it should be)")
    return 0
  fi
  n="$(grep -c -F -f "$WORK/token" "$WORK/out" || true)"
  echo "checked: $PHASE$name ($(wc -c <"$WORK/out") bytes, $n match(es))"
  [ "$n" -eq 0 ] || LEAKS+=("$PHASE$name: $n match(es)")
}

# The body of POST /secrets. Plan and implement each redeem the handle, so it needs more than one use.
secret_body() { LEAK_TOKEN="$(head -n1 "$WORK/token")" jq -n '{value: env.LEAK_TOKEN, uses: 20, ttl_s: 3600}'; }

wait_state() {  # wait_state STATE [TRIES]
  local i view state
  for i in $(seq 1 "${2:-90}"); do
    view="$(wcurl "$WRAPPER/runs/$RUN_ID" 2>/dev/null || true)"
    state="$(jq -r '.state // empty' <<<"$view" 2>/dev/null)"
    [ "$state" = "$1" ] && return 0
    case "$state" in FAILED | CANCELLED | BUDGET_EXCEEDED | COMPLETED) echo "setup error: run $RUN_ID ended in $state while waiting for $1" >&2; exit 2 ;; esac
    sleep 1
  done
  return 1
}

AGENT_PROJECT="ticket-agent$SUFFIX"
containers=""
for p in "temporal$SUFFIX" "n8n-compose$SUFFIX" "$AGENT_PROJECT"; do
  containers+="$(docker ps -a --filter "label=com.docker.compose.project=$p" --format '{{.Names}}' 2>/dev/null || true)"$'\n'
done
containers="$(grep -v '^$' <<<"$containers" || true)"
[ -n "$containers" ] || { echo "setup error: no stack containers found, run ./scripts/stack.sh mock up" >&2; exit 2; }
RUNNER="$(grep -E -- '-agent-runner-[0-9]+$' <<<"$containers" | head -n1 || true)"
TEMPORAL="$(grep -E -- '^temporal.*-temporal-[0-9]+$' <<<"$containers" | head -n1 || true)"
[ -n "$RUNNER" ] || { echo "setup error: no agent-runner container in project $AGENT_PROJECT" >&2; exit 2; }
[ -n "$TEMPORAL" ] || { echo "setup error: no temporal container" >&2; exit 2; }

wcurl "$WRAPPER/runs/active" >/dev/null 2>&1 || { echo "setup error: wrapper not reachable at $WRAPPER" >&2; exit 2; }

# The secret handle run RUN_ID was started with, from the input of its first Temporal event. Payloads carry no codec, so
# the input is base64 JSON. The handle is not the token: redeeming it needs the integration key.
run_handle() {
  docker exec "$TEMPORAL" temporal workflow show --workflow-id "$RUN_ID" --output json \
    | jq -r 'first(.events[]? | .workflowExecutionStartedEventAttributes.input.payloads[0].data // empty) | @base64d | fromjson | .secret_handle // empty'
}

if [ -z "$RUN_ARG" ]; then
  OWN_RUN=true
  # Start through the n8n webhooks (the web app's own path, no integration key) when n8n answers, else straight at the wrapper.
  if curl -fsS -m 10 "$SFCT_N8N_URL/webhook/profile" >/dev/null 2>&1; then
    VIA_N8N=true
    start_curl() { curl -fsS -m 30 "$@"; }
    SECRETS_URL="$SFCT_N8N_URL/webhook/secrets"
    RUNS_URL="$SFCT_N8N_URL/webhook/runs"
  else
    VIA_N8N=false
    start_curl() { wcurl "$@"; }
    SECRETS_URL="$WRAPPER/secrets"
    RUNS_URL="$WRAPPER/runs"
    UNCHECKED+=("n8n executions (n8n is not reachable at $SFCT_N8N_URL, so the run was started at the wrapper)")
  fi

  secret_body >"$WORK/body"
  HANDLE="$(start_curl -X POST "$SECRETS_URL" -H 'Content-Type: application/json' --data-binary @"$WORK/body" | jq -r '.handle // empty')" \
    || { echo "setup error: POST $SECRETS_URL failed" >&2; exit 2; }
  [ -n "$HANDLE" ] || { echo "setup error: POST /secrets returned no handle" >&2; exit 2; }

  jq -n --arg t "$TICKET_ID" --arg h "$HANDLE" '{ticket_id: $t, budget_preset: "200k", secret_handle: $h, claude_model: "claude-sonnet-4-5"}' >"$WORK/body"
  RUN_ID="$(start_curl -X POST "$RUNS_URL" -H 'Content-Type: application/json' --data-binary @"$WORK/body" | jq -r '.run_id // empty')" \
    || { echo "setup error: POST $RUNS_URL failed (ticket $TICKET_ID busy, or the rate cap?)" >&2; exit 2; }
  [ -n "$RUN_ID" ] || { echo "setup error: POST /runs returned no run id" >&2; exit 2; }

  wait_state AWAITING_PLAN_APPROVAL || { echo "setup error: run $RUN_ID never reached the plan gate" >&2; exit 2; }
  printf '{}' >"$WORK/body"
  wcurl -X POST "$WRAPPER/runs/$RUN_ID/actions/approve_plan" -H 'Content-Type: application/json' --data-binary @"$WORK/body" >/dev/null \
    || { echo "setup error: approve_plan failed" >&2; exit 2; }
  wait_state AWAITING_MR_REVIEW 180 || { echo "setup error: run $RUN_ID never reached the MR gate" >&2; exit 2; }

  # Proof the run used the token: its implement step exists, and the wrapper's non-secret view of the handle shows uses were
  # spent (the runner redeems it at the start of every plan and implement job, whatever the harness is).
  USES_LEFT="$(wcurl "$WRAPPER/secrets/$HANDLE" | jq -r '.uses_left // empty')" \
    || { echo "setup error: the handle is gone or unreadable at $WRAPPER/secrets/<handle>" >&2; exit 2; }
  [ -n "$USES_LEFT" ] && [ "$USES_LEFT" -lt 20 ] || { echo "setup error: the handle still has all its uses, so the runner never redeemed it" >&2; exit 2; }
  wcurl "$WRAPPER/runs/$RUN_ID" | jq -e '[.steps[]? | select(.step == "implement")] | length > 0' >/dev/null \
    || { echo "setup error: run $RUN_ID has no implement step, so the token was never used" >&2; exit 2; }
else
  RUN_ID="$RUN_ARG"
  # The run was started elsewhere, by the Start page or another script: n8n's executions hold it either way.
  VIA_N8N=true
  VIEW="$(wcurl "$WRAPPER/runs/$RUN_ID")" || { echo "setup error: the wrapper has no run $RUN_ID" >&2; exit 2; }
  STATE="$(jq -r '.state // empty' <<<"$VIEW")"
  [ "$STATE" = AWAITING_MR_REVIEW ] \
    || { echo "setup error: run $RUN_ID is $STATE, not at its MR gate: its handle can only be read before the run ends, and the places hold all they will once the merge request is open" >&2; exit 2; }
  jq -e '[.steps[]? | select(.step == "implement")] | length > 0' >/dev/null <<<"$VIEW" \
    || { echo "setup error: run $RUN_ID has no implement step, so the token was never used" >&2; exit 2; }
  TICKET_ID="$(jq -r '.ticket.id // empty' <<<"$VIEW")"
  [ -n "$TICKET_ID" ] || { echo "setup error: run $RUN_ID names no ticket" >&2; exit 2; }
  HANDLE="$(run_handle)" || { echo "setup error: could not read run $RUN_ID's history from Temporal" >&2; exit 2; }
  [ -n "$HANDLE" ] || { echo "setup error: run $RUN_ID was started without a secret handle, so it ran with no token of its own" >&2; exit 2; }
  USES_LEFT="$(wcurl "$WRAPPER/secrets/$HANDLE" | jq -r '.uses_left // empty')" \
    || { echo "setup error: run $RUN_ID's handle is gone or expired, so its token cannot be read to search for" >&2; exit 2; }
  [ -n "$USES_LEFT" ] && [ "$USES_LEFT" -ge 1 ] || { echo "setup error: run $RUN_ID's handle has no use left to redeem" >&2; exit 2; }
  # The token goes from the redeem answer into the pattern file through a pipe and a shell variable, never into argv or
  # output, and the answer file is removed at once.
  printf '{}' >"$WORK/body"
  wcurl -X POST "$WRAPPER/secrets/$HANDLE/redeem" -H 'Content-Type: application/json' --data-binary @"$WORK/body" >"$WORK/redeemed" \
    || { rm -f "$WORK/redeemed"; echo "setup error: redeeming run $RUN_ID's handle failed" >&2; exit 2; }
  token_patterns "$(jq -r '.value // empty' "$WORK/redeemed")" >"$WORK/token"
  rm -f "$WORK/redeemed"
  [ "$(head -n1 "$WORK/token" | wc -c)" -gt 20 ] || { echo "setup error: run $RUN_ID's handle redeemed to no token" >&2; exit 2; }
  echo "run $RUN_ID at its MR gate: redeemed one use of its handle ($((USES_LEFT - 1)) left) to search for its token"
fi

n8n_executions() {  # newest executions with data, following nextCursor up to 5 pages
  local cursor="" url page i
  for i in 1 2 3 4 5; do
    url="$SFCT_N8N_URL/api/v1/executions?includeData=true&limit=100${cursor:+&cursor=$cursor}"
    page="$(printf 'header = "X-N8N-API-KEY: %s"\n' "$N8N_API_KEY" | curl -fsS -m 60 -K - "$url")" || return 1
    printf '%s\n' "$page"
    cursor="$(jq -r '.nextCursor // empty' <<<"$page")"
    [ -n "$cursor" ] || return 0
  done
}

mr_pages() {  # mr_pages URL_BASE [HEADER...]: every page of 100, until an empty one (10 pages at most)
  local base="$1" page i
  shift
  for i in $(seq 1 10); do
    page="$(curl -fsS -m 30 "$@" "$base&per_page=100&page=$i")" || return 1
    printf '%s\n' "$page"
    [ "$(jq 'length' <<<"$page")" -gt 0 ] || return 0
  done
}

# Every page of a list from the real repo. The sandbox library reads the token itself and keeps it off argv and out of output.
live_github() { ( source "$(dirname "${BASH_SOURCE[0]}")/lib/sandbox.sh"; gh_all "$1" ); }

BRANCH="agent/$TICKET_ID-${RUN_ID: -8}"
[ -z "$RUN_ARG" ] || BRANCH="$(jq -r --arg b "$BRANCH" '.mr.branch // $b' <<<"$VIEW")"

# The traces of the run's steps: the first implement step's must have entries, a trace the step really wrote. Every other
# plan and implement step follows, such as a plan session or a second iteration after the plan was sent back.
trace() {
  local step it
  wcurl "$WRAPPER/runs/$RUN_ID/trace?step=implement&iteration=1" | tee "$WORK/trace.json"
  jq -e '.entries | length > 0' "$WORK/trace.json" >/dev/null || return 1
  wcurl "$WRAPPER/runs/$RUN_ID" \
    | jq -r '.steps[]? | select(.step == "plan" or (.step == "implement" and (.iteration // 1) != 1)) | "\(.step) \(.iteration // 1)"' >"$WORK/steps" \
    || return 1
  while read -r step it; do
    wcurl "$WRAPPER/runs/$RUN_ID/trace?step=$step&iteration=$it" || return 1
  done <"$WORK/steps"
}
LOCAL_BACKEND="ticket-agent${SUFFIX}-local-backend-1"
DISPATCH_HOST="$(grep -E -- '-dispatch-host-[0-9]+$' <<<"$containers" | head -n1 || true)"

search_all() {
  # Temporal: the run's history. The run id is a plain workflowId in the output whatever the payload encoding.
  place "temporal history for run $RUN_ID" "$RUN_ID" docker exec "$TEMPORAL" temporal workflow show --workflow-id "$RUN_ID" --output json
  # api-runs-start keeps no execution data (its body carries the secret handle), so the run id is not what proves this place
  # holds the run's own executions. The branch does: the worker's open-merge-request call carries it with either harness.
  ! $VIA_N8N || place "n8n executions" "$BRANCH" n8n_executions
  place "wrapper run view" "$RUN_ID" wcurl "$WRAPPER/runs/$RUN_ID"
  place "wrapper run trace" "" trace
  # Runner job state (/jobs/<id>) and traces are files on its volume: the listing proves the implement job is there.
  place "runner jobs volume (state and traces)" "$RUN_ID-implement-" docker exec "$RUNNER" sh -c 'find /jobs -type f; find /jobs -type f -exec cat {} +'

  # Logs and inspect of every stack container. The runner and wrapper logs of a run are never empty.
  local c want
  while read -r c; do
    [ -n "$c" ] || continue
    want="-"
    case "$c" in *-agent-runner-[0-9]*) want="$RUN_ID-" ;; *-wrapper-[0-9]*) want="" ;; esac
    place "docker logs $c" "$want" bash -c 'docker logs "$1" 2>&1' _ "$c"
    place "docker inspect $c" "$c" docker inspect "$c"
  done <<<"$containers"

  # The stand-in dispatch host, when the stack has one: the token passes through it, so no file there may keep it. Its repo
  # reflog is the positive control, a plain text file the host always has.
  [ -z "$DISPATCH_HOST" ] \
    || place "dispatch host files" "workspace template copy" docker exec "$DISPATCH_HOST" sh -c 'find /home/lab /run /tmp -type f -exec cat {} + 2>/dev/null; true'

  # The merge request body on the mock code host: the run's own branch must be listed.
  case "$LIVE:$CODEHOST" in
    true:github) place "pull request bodies (GitHub)" "$BRANCH" live_github "/pulls?state=all" ;;
    true:*) UNCHECKED+=("merge request body (live code host backend $CODEHOST is not read)") ;;
    false:github) place "merge request body (mock github)" "$BRANCH" mr_pages "$MOCK/github/repos/mock/sandbox/pulls?state=all" -H "Authorization: Bearer mock-token-not-a-secret" -H "X-GitHub-Api-Version: 2022-11-28" ;;
    false:gitlab) place "merge request body (mock gitlab)" "$BRANCH" mr_pages "$MOCK/gitlab/api/v4/projects/mock%2Fsandbox/merge_requests?state=all" -H "PRIVATE-TOKEN: mock-token-not-a-secret" ;;
    false:local) place "merge request records (local code host)" "$BRANCH" docker exec "$LOCAL_BACKEND" sh -c 'cat /local-git/mrs/*.json' ;;
    *) UNCHECKED+=("merge request body (code host backend $CODEHOST is not a mock one)") ;;
  esac

  # The ticket's comments on the mock tracker, where the run posts what it did. A run at its MR gate may have posted none
  # yet, so an empty list still counts as read.
  case "$LIVE:$TRACKER" in
    true:github) place "ticket comments (GitHub issue $TICKET_ID)" "-" live_github "/issues/$TICKET_ID/comments" ;;
    true:*) UNCHECKED+=("ticket comments (live tracker backend $TRACKER is not read)") ;;
    false:github) place "ticket comments (mock github issue $TICKET_ID)" "-" curl -fsS -m 30 -H "Authorization: Bearer mock-token-not-a-secret" -H "X-GitHub-Api-Version: 2022-11-28" "$MOCK/github/repos/mock/sandbox/issues/$TICKET_ID/comments?per_page=100" ;;
    false:file) place "ticket file (file tracker, with the agent's comments)" "acceptance_criteria" docker exec "$LOCAL_BACKEND" sh -c 'cat /tickets/*' ;;
    *) UNCHECKED+=("ticket comments (tracker backend $TRACKER has no mock comments to read)") ;;
  esac
}

[ -z "$RUN_ARG" ] || PHASE="at the MR gate: "
search_all

if $FINISH; then
  printf '{}' >"$WORK/body"
  wcurl -X POST "$WRAPPER/runs/$RUN_ID/actions/approve_mr" -H 'Content-Type: application/json' --data-binary @"$WORK/body" >/dev/null \
    || { echo "setup error: approve_mr failed for run $RUN_ID" >&2; exit 2; }
  wait_state COMPLETED 180 || { echo "setup error: run $RUN_ID did not complete after its merge request was approved" >&2; exit 2; }
  # The workflow marks the run COMPLETED before it records the run and revokes the handle, each its own activity, so the
  # handle is read until it goes, not once.
  for _ in $(seq 1 "${SFCT_HANDLE_WAIT_S:-30}"); do
    code="$(wcurl -o /dev/null -w '%{http_code}' "$WRAPPER/secrets/$HANDLE" 2>/dev/null || true)"
    [ "$code" != 404 ] || break
    sleep 1
  done
  if [ "$code" = 404 ]; then echo "checked: the handle is revoked now the run has completed"; else LEAKS+=("the run's handle still answers ($code) after the run completed"); fi
  PHASE="after the run completed: "
  search_all
fi

cancel_run
RUN_ID=""

if [ "${#UNCHECKED[@]}" -gt 0 ]; then
  for u in "${UNCHECKED[@]}"; do echo "NOT CHECKED: $u" >&2; done
  [ "${#LEAKS[@]}" -eq 0 ] || for l in "${LEAKS[@]}"; do echo "LEAK: $l" >&2; done
  exit 2
fi
if [ "${#LEAKS[@]}" -gt 0 ]; then
  for l in "${LEAKS[@]}"; do echo "LEAK: $l"; done
  exit 1
fi
if [ -n "$RUN_ARG" ]; then echo "OK: run $RUN_ARG's token is absent from every checked place"; else echo "OK: the fake token is absent from every checked place"; fi
