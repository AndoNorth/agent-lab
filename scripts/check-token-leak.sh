#!/usr/bin/env bash
# check-token-leak.sh
#
# Starts one mock-profile run with a fake per-run Claude token (sk-ant-oat01-LEAKCHECK<random>) through the wrapper's
# secret store, lets it reach the MR gate, then looks for the token in every place it must never be: Temporal history of
# the run, n8n executions, the logs and `docker inspect` of every stack container, the wrapper's run view and trace, the
# runner's job state and traces on its volume, and the merge request body on the mock code host.
#
# Needs the stack up: ./scripts/stack.sh mock up. The mock profile only: the MR body check reads the mock GitHub or GitLab.
# Exit 0: absent everywhere. Exit 1: found, naming each place with a count (the token and its surroundings are never
# printed). Exit 2: setup error, or a place that could not be checked ("NOT CHECKED: <reason>").
#
# Environment: AIATM_STACK_SUFFIX (isolated copy), AIATM_WRAPPER_PORT (8100), AIATM_N8N_URL, AIATM_MOCK_ADMIN_DIRECT_URL,
# AIATM_INTEGRATION_KEY and N8N_API_KEY (or the files scripts/lib/n8n.sh reads), AIATM_CODEHOST_BACKEND (github|gitlab).

set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/lib/n8n.sh"

for c in docker curl jq; do
  command -v "$c" >/dev/null || { echo "setup error: $c is required" >&2; exit 2; }
done
n8n_load_config
[ -n "$AIATM_INTEGRATION_KEY" ] || { echo "setup error: AIATM_INTEGRATION_KEY not found" >&2; exit 2; }

SUFFIX="${AIATM_STACK_SUFFIX:-}"
WRAPPER="http://localhost:${AIATM_WRAPPER_PORT:-8100}"
MOCK="${AIATM_MOCK_ADMIN_DIRECT_URL%/_admin}"
CODEHOST="${AIATM_CODEHOST_BACKEND:-github}"
TICKET_ID=2
WORK="$(mktemp -d)"
chmod 700 "$WORK"
RUN_ID=""
LEAKS=()
UNCHECKED=()

# The token goes to files and stdin only, never to argv.
LEAK_TOKEN="sk-ant-oat01-LEAKCHECK$(LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 24 || true)"
export LEAK_TOKEN
printf '%s' "$LEAK_TOKEN" >"$WORK/token"
unset LEAK_TOKEN

# curl with the key on stdin as a config, so it is not in argv. Extra curl args follow, a body comes from $WORK/body.
wcurl() { printf 'header = "X-Integration-Key: %s"\n' "$AIATM_INTEGRATION_KEY" | curl -fsS -m 30 -K - "$@"; }

cancel_run() {
  [ -n "$RUN_ID" ] || return 0
  printf '{}' >"$WORK/body"
  wcurl -X POST "$WRAPPER/runs/$RUN_ID/actions/cancel" -H 'Content-Type: application/json' --data-binary @"$WORK/body" >/dev/null 2>&1 || true
}
cleanup() { cancel_run; rm -rf "$WORK"; }
trap cleanup EXIT

# place NAME CMD...  runs CMD, counts lines holding the token. A failing CMD is NOT CHECKED, never a pass.
place() {
  local name="$1" n
  shift
  if ! "$@" >"$WORK/out" 2>"$WORK/err"; then
    UNCHECKED+=("$name ($(head -c 120 "$WORK/err" | tr '\n' ' '))")
    return 0
  fi
  n="$(grep -c -F -f "$WORK/token" "$WORK/out" || true)"
  [ "$n" -eq 0 ] || LEAKS+=("$name: $n match(es)")
}

# Pipes in the token-free rendering of a request body for POST /secrets, from the token file via jq's env.
secret_body() { LEAK_TOKEN="$(cat "$WORK/token")" jq -n '{value: env.LEAK_TOKEN, uses: 1, ttl_s: 600}'; }

wait_state() {  # wait_state STATE [TRIES]
  local i view
  for i in $(seq 1 "${2:-90}"); do
    view="$(wcurl "$WRAPPER/runs/$RUN_ID" 2>/dev/null || true)"
    [ "$(jq -r '.state // empty' <<<"$view" 2>/dev/null)" = "$1" ] && return 0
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

secret_body >"$WORK/body"
HANDLE="$(wcurl -X POST "$WRAPPER/secrets" -H 'Content-Type: application/json' --data-binary @"$WORK/body" | jq -r '.handle // empty')" \
  || { echo "setup error: POST /secrets failed" >&2; exit 2; }
[ -n "$HANDLE" ] || { echo "setup error: POST /secrets returned no handle" >&2; exit 2; }

jq -n --arg t "$TICKET_ID" --arg h "$HANDLE" '{ticket_id: $t, budget_preset: "200k", secret_handle: $h, claude_model: "claude-sonnet-4-5"}' >"$WORK/body"
RUN_ID="$(wcurl -X POST "$WRAPPER/runs" -H 'Content-Type: application/json' --data-binary @"$WORK/body" | jq -r '.run_id // empty')" \
  || { echo "setup error: POST /runs failed (ticket $TICKET_ID busy, or the rate cap?)" >&2; exit 2; }
[ -n "$RUN_ID" ] || { echo "setup error: POST /runs returned no run id" >&2; exit 2; }

wait_state AWAITING_PLAN_APPROVAL || { echo "setup error: run $RUN_ID never reached the plan gate" >&2; exit 2; }
printf '{}' >"$WORK/body"
wcurl -X POST "$WRAPPER/runs/$RUN_ID/actions/approve_plan" -H 'Content-Type: application/json' --data-binary @"$WORK/body" >/dev/null \
  || { echo "setup error: approve_plan failed" >&2; exit 2; }
wait_state AWAITING_MR_REVIEW 180 || { echo "setup error: run $RUN_ID never reached the MR gate" >&2; exit 2; }

# Temporal: the run's history, plus the workflow list.
place "temporal history for run $RUN_ID" docker exec "$TEMPORAL" temporal workflow show --workflow-id "$RUN_ID" --output json
place "temporal workflow list" docker exec "$TEMPORAL" temporal workflow list --output json

# n8n executions with their data (the newest 250 hold this run).
place "n8n executions" bash -c 'printf "header = \"X-N8N-API-KEY: %s\"\n" "$1" | curl -fsS -m 60 -K - "$2/api/v1/executions?includeData=true&limit=250"' _ "$N8N_API_KEY" "$AIATM_N8N_URL"

# Wrapper views of the run.
place "wrapper run view" wcurl "$WRAPPER/runs/$RUN_ID"
place "wrapper run trace" wcurl "$WRAPPER/runs/$RUN_ID/trace?step=implement&iteration=1"

# Runner job state (/jobs/<id>) and traces are files on its volume.
place "runner jobs volume (state and traces)" docker exec "$RUNNER" sh -c 'find /jobs -type f -exec cat {} +'

# Logs and inspect of every stack container.
while read -r c; do
  [ -n "$c" ] || continue
  place "docker logs $c" bash -c 'docker logs "$1" 2>&1' _ "$c"
  place "docker inspect $c" docker inspect "$c"
done <<<"$containers"

# The merge request body on the mock code host.
case "$CODEHOST" in
  github) place "merge request body (mock github)" bash -c 'curl -fsS -m 30 -H "Authorization: Bearer mock-token-not-a-secret" -H "X-GitHub-Api-Version: 2022-11-28" "$1/github/repos/mock/sandbox/pulls?state=all"' _ "$MOCK" ;;
  gitlab) place "merge request body (mock gitlab)" bash -c 'curl -fsS -m 30 -H "PRIVATE-TOKEN: mock-token-not-a-secret" "$1/gitlab/api/v4/projects/mock%2Fsandbox/merge_requests?state=all"' _ "$MOCK" ;;
  *) UNCHECKED+=("merge request body (code host backend $CODEHOST is not a mock one)") ;;
esac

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
echo "OK: the fake token is absent from every checked place"
