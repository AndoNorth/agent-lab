#!/usr/bin/env bash
# live-pass.sh
#
# One command for a live pass on the sandbox repo, from a clean sandbox to a clean sandbox:
#   1. a private Ollama with a 32768 context (scripts/ollama-private.sh), unless --host-ollama or --stand-in
#   2. scripts/reset-sandbox.sh, so every ticket is agent:ready with no comment of the agent and no agent/* branch
#   3. scripts/stack.sh live up (the stacks are left running when the pass ends, --down stops them)
#   4. for each ticket: what GitHub holds before, then scripts/check-live.sh, which starts the run through the
#      product's own API, answers questions only with --answer (otherwise a person answers on the run page),
#      approves both gates and compares each step with GitHub, then what GitHub holds after (scripts/verify-sandbox.sh)
#   5. unless --keep: each run of this pass that is not finished, such as one a failed check left at a gate, is cancelled,
#      so the next pass on its ticket is not refused as ticket_busy, then scripts/reset-sandbox.sh again. The private
#      Ollama is stopped if this script started it
# It spends only local inference and writes only to the sandbox repo named by SFCT_GITHUB_REPO. With --stand-in it spends
# a person's own Claude token instead, which is the one thing a script cannot supply (see below).
#
# Usage:
#   ./scripts/live-pass.sh [--ticket KEY|NUMBER]... [--answer] [--keep] [--down] [--host-ollama] [--cancel]
#   ./scripts/live-pass.sh --stand-in [--ticket KEY|NUMBER]... [--run ID | --claude-token-file FILE] [--keep] [--down]
#
#   --ticket       a ticket to run, by key (BUG-403) or issue number, repeatable, in order. Default BUG-403.
#                  BUG-404 is the vague one that asks questions: add --answer, or answer on its run page
#   --answer       answer clarifying questions with SFCT_ANSWER_TEXT (see check-live.sh)
#   --keep         leave the sandbox and an unfinished run as the pass ended, to look at them, instead of cancelling the run
#                  and resetting the sandbox
#   --down         stop the three stacks at the end
#   --host-ollama  use the host's Ollama on SFCT_OLLAMA_HOST_PORT (default 11434) instead of a private one. It is
#                  not touched, so it needs OLLAMA_CONTEXT_LENGTH=32768 itself
#   --cancel       also run check-live.sh's cancel check on a second ticket
#   --stand-in     the route for a machine with no GPU: the stand-in dispatch host runs the real claude (stack.sh with
#                  SFCT_MOCK_DISPATCH_KEY and SFCT_DISPATCH_CLAUDE=real) on Claude models (SFCT_MODEL_PLAN and
#                  SFCT_MODEL_IMPLEMENT, default anthropic/claude-haiku-5-5), with no Ollama. The run needs a Claude token of the
#                  person's own, so the pass stops at the Start page and waits (SFCT_HUMAN_WAIT_S, default 900) for them to
#                  paste it, pick the ticket, Haiku 5.5, low effort and the 200k preset, and start the run. Then it runs
#                  check-live.sh --run (which approves the plan), check-token-leak.sh --run --finish (which approves the
#                  merge request and searches every place, GitHub's pull request and ticket comments included, for the
#                  token) and check-live.sh --run again for the checks after the approval. One ticket at a time:
#                  --cancel and --answer are not part of this route. The key the runner uses for the stand-in is made in
#                  stacks/ticket-agent/data/dispatch<suffix>/ unless SFCT_MOCK_DISPATCH_KEY names one
#                  SFCT_START_PAGE_URL names the Start page it tells the person to open (default n8n's own URL, which serves no
#                  page), and SFCT_LIVE_PASS_AFTER_UP a command to run once the stacks are up, such as starting the web app
#   --run ID       with --stand-in: use this run, which the person has started, instead of waiting for one
#   --claude-token-file FILE
#                  with --stand-in: start the run with the token in FILE (a mode-0600 file with a CLAUDE_SUB_TOKEN=
#                  line, read here and never printed or exported) instead of waiting for a person on the Start page. It holds
#                  the token the way the Start page does (POST /webhook/secrets, then POST /webhook/runs with Haiku, low effort
#                  and the 200k preset), and every check after it is the same
#
# An isolated copy of the stacks (SFCT_STACK_SUFFIX and the ports, see docs/guides/dev-env-setup.md) is used as given:
# set SFCT_N8N_URL and SFCT_WRAPPER_PORT to match. Exit status is 1 when a check failed.

set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/lib/n8n.sh"

TICKETS=()
ANSWER=()
KEEP=false
DOWN=false
HOST_OLLAMA=false
STAND_IN=false
RUN_ARG=""
TOKEN_FILE=""
CANCEL=()
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket) TICKETS+=("${2:?--ticket needs a key or number}"); shift 2 ;;
    --answer) ANSWER=(--answer); shift ;;
    --keep) KEEP=true; shift ;;
    --down) DOWN=true; shift ;;
    --host-ollama) HOST_OLLAMA=true; shift ;;
    --stand-in) STAND_IN=true; shift ;;
    --run) RUN_ARG="${2:?--run needs a run id}"; shift 2 ;;
    --claude-token-file) TOKEN_FILE="${2:?--claude-token-file needs a file}"; shift 2 ;;
    --cancel) CANCEL=(--cancel); shift ;;
    *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
[ ${#TICKETS[@]} -gt 0 ] || TICKETS=(BUG-403)
if $STAND_IN; then
  [ ${#CANCEL[@]} -eq 0 ] && [ ${#ANSWER[@]} -eq 0 ] && ! $HOST_OLLAMA || { echo "--stand-in takes no --cancel, --answer or --host-ollama" >&2; exit 2; }
  [ ${#TICKETS[@]} -eq 1 ] || { echo "--stand-in runs one ticket: the person starts the run with their own token" >&2; exit 2; }
  [ -z "$TOKEN_FILE" ] || [ -z "$RUN_ARG" ] || { echo "--claude-token-file starts a run and --run names one: use one of them" >&2; exit 2; }
  if [ -n "$TOKEN_FILE" ]; then
    # Refused before the sandbox is touched, and without saying what the file holds.
    [ -f "$TOKEN_FILE" ] || { echo "no token file at $TOKEN_FILE" >&2; exit 2; }
    [ "$(stat -c %a "$TOKEN_FILE")" = 600 ] || { echo "$TOKEN_FILE must be mode 600" >&2; exit 2; }
    grep -q '^CLAUDE_SUB_TOKEN=.' "$TOKEN_FILE" || { echo "$TOKEN_FILE has no CLAUDE_SUB_TOKEN= line" >&2; exit 2; }
  fi
else
  [ -z "$RUN_ARG$TOKEN_FILE" ] || { echo "--run and --claude-token-file belong to --stand-in" >&2; exit 2; }
fi

OLLAMA_STARTED=false
# The run ids listed once the stack is up, as a JSON array: runs of earlier passes stay listed (stack.sh live down keeps the
# Temporal history), so a run missing from it is this pass's. Empty until then, and when the list could not be read.
RUNS_BEFORE=""
runs_of_this_pass() { curl -s -m 30 "$SFCT_N8N_URL/webhook/runs" | jq -c --argjson b "$RUNS_BEFORE" '[.[] | select(.run_id | IN($b[]) | not)]'; }

# A run of this pass that is not finished holds its ticket, so the next pass on it is refused as ticket_busy, and the reset
# that follows closes its pull request anyway. So it is cancelled, and waited for until it has ended, before that reset.
cancel_unfinished_runs() {
  [ -n "$RUNS_BEFORE" ] || return 0
  local runs id rc=0
  runs="$(runs_of_this_pass)" || { echo "could not read the run list, so a run this pass left unfinished may still hold its ticket" >&2; return 1; }
  for id in $(jq -r '.[] | select(.state | IN("COMPLETED", "CANCELLED") | not) | .run_id' <<<"$runs"); do
    echo "cancelling run $id, which this pass left $(jq -r --arg id "$id" '.[] | select(.run_id == $id) | .state' <<<"$runs")"
    cancel_run "$id" || rc=1
  done
  return "$rc"
}

cleanup() {
  local rc=$?
  $KEEP || cancel_unfinished_runs || rc=1
  $KEEP || "$ROOT/scripts/reset-sandbox.sh" || rc=1
  if $OLLAMA_STARTED; then "$ROOT/scripts/ollama-private.sh" stop || true; fi
  $DOWN && "$ROOT/scripts/stack.sh" live down || true
  exit "$rc"
}
trap cleanup EXIT

step() { echo; echo "== $*"; }

if $STAND_IN; then
  # Claude models and the real claude on the stand-in host, which stack.sh turns into a stack with no Ollama.
  export SFCT_MODEL_PLAN="${SFCT_MODEL_PLAN:-anthropic/claude-haiku-5-5}" SFCT_MODEL_IMPLEMENT="${SFCT_MODEL_IMPLEMENT:-anthropic/claude-haiku-5-5}"
  export SFCT_DISPATCH_CLAUDE=real
  if [ -z "${SFCT_MOCK_DISPATCH_KEY:-}" ]; then
    # Made once, here, and never in ~/.ssh: the runner mounts it and the stand-in accepts its .pub.
    key_dir="$ROOT/stacks/ticket-agent/data/dispatch${SFCT_STACK_SUFFIX:-}"
    mkdir -p "$key_dir"
    [ -f "$key_dir/id" ] || ssh-keygen -q -t ed25519 -N '' -C "sfct-live-pass${SFCT_STACK_SUFFIX:-}" -f "$key_dir/id"
    chmod 600 "$key_dir/id"
    export SFCT_MOCK_DISPATCH_KEY="$key_dir/id"
  fi
elif $HOST_OLLAMA; then
  export SFCT_OLLAMA=host
else
  step "private ollama"
  export SFCT_OLLAMA=host SFCT_OLLAMA_HOST_PORT="${SFCT_OLLAMA_PRIVATE_PORT:-11500}"
  if "$ROOT/scripts/ollama-private.sh" status >/dev/null 2>&1; then echo "already running, left alone"; else OLLAMA_STARTED=true; fi
  "$ROOT/scripts/ollama-private.sh" start
  # One relay per port is enough: another copy of the stacks may already forward this port to the private Ollama.
  if (ss -ltn 2>/dev/null | awk '{print $4}' | grep -qx "${SFCT_OLLAMA_RELAY_BIND:-172.17.0.1}:$SFCT_OLLAMA_HOST_PORT"); then export SFCT_OLLAMA_RELAY="${SFCT_OLLAMA_RELAY:-skip}"; fi
fi

step "reset the sandbox"
"$ROOT/scripts/reset-sandbox.sh"

step "live stack up"
"$ROOT/scripts/stack.sh" live up
n8n_load_config
RUNS_BEFORE="$(curl -s -m 30 "$SFCT_N8N_URL/webhook/runs" | jq -c '[.[].run_id]')" || RUNS_BEFORE=""
[ -n "$RUNS_BEFORE" ] || echo "could not read the run list, so a run this pass leaves unfinished is not cancelled at the end" >&2
# What starts the web app that serves the Start page, once the stack is up (the sandbox skill sets it: the web app proxies to this copy's n8n).
[ -z "${SFCT_LIVE_PASS_AFTER_UP:-}" ] || [ -n "$TOKEN_FILE" ] || "$SFCT_LIVE_PASS_AFTER_UP"

FAILED=0
for want in "${TICKETS[@]}"; do
  # The Start page's list of ready tickets is the product's own view, so it also resolves a key to an issue number.
  id="$(curl -s -m 30 "$SFCT_N8N_URL/webhook/tickets" | jq -r --arg w "$want" '[.[] | select(.id == $w or .key == $w or (.title | startswith($w + ":")))][0].id // empty')"
  [ -n "$id" ] || { echo "no ready ticket $want on the Start page (is the sandbox seeded and reset?)" >&2; exit 2; }
  step "ticket $want (#$id): GitHub before"
  "$ROOT/scripts/verify-sandbox.sh" "$id"
  step "ticket $want (#$id): the run"
  if $STAND_IN; then
    run="$RUN_ARG"
    if [ -n "$TOKEN_FILE" ]; then
      # The Start page's own two calls, with the token read from the file into one process's environment only.
      handle="$(CLAUDE_TOKEN="$(grep -m1 '^CLAUDE_SUB_TOKEN=' "$TOKEN_FILE" | cut -d= -f2- | sed -E "s/^(['\"])(.*)\\1\$/\\2/")" jq -n '{value: env.CLAUDE_TOKEN, uses: 8, ttl_s: 3600}' |
        curl -sS -m 30 -X POST "$SFCT_N8N_URL/webhook/secrets" -H 'Content-Type: application/json' --data-binary @- | jq -r '.handle // empty')" || true
      [ -n "$handle" ] || { echo "POST /webhook/secrets returned no handle" >&2; exit 2; }
      run="$(jq -n --arg t "$id" --arg h "$handle" '{ticket_id: $t, budget_preset: "200k", secret_handle: $h, claude_model: "haiku", claude_effort: "low"}' |
        curl -sS -m 30 -X POST "$SFCT_N8N_URL/webhook/runs" -H 'Content-Type: application/json' --data-binary @- | tee "${TMPDIR:-/tmp}/live-pass-start.$$" | jq -r 'if .error then empty else .run_id // empty end')" || true
      [ -n "$run" ] || { echo "POST /webhook/runs started no run on #$id: $(cat "${TMPDIR:-/tmp}/live-pass-start.$$" 2>/dev/null)" >&2; rm -f "${TMPDIR:-/tmp}/live-pass-start.$$"; exit 2; }
      rm -f "${TMPDIR:-/tmp}/live-pass-start.$$"
    elif [ -z "$run" ]; then
      # Only a run not listed once the stack was up is the person's new one.
      before="${RUNS_BEFORE:-[]}"
      if [ -n "${SFCT_START_PAGE_URL:-}" ]; then
        echo "Open the Start page ($SFCT_START_PAGE_URL), paste your Claude token, pick $want, Claude Haiku 5.5 at low effort and the 200k preset, and start the run."
      else
        echo "n8n at $SFCT_N8N_URL serves no Start page. Start the web app against this stack: (cd web && SFCT_N8N_PROXY=$SFCT_N8N_URL vp dev), open its URL,"
        echo "paste your Claude token, pick $want, Claude Haiku 5.5 at low effort and the 200k preset, and start the run."
      fi
      echo "waiting up to ${SFCT_HUMAN_WAIT_S:-900}s for a run on #$id that carries a token of its own"
      for _ in $(seq 1 $((${SFCT_HUMAN_WAIT_S:-900} / 3))); do
        run="$(curl -s -m 30 "$SFCT_N8N_URL/webhook/runs" | jq -r --arg t "$id" --argjson b "$before" '[.[]? | select(((.ticket.id // .ticket_id // "") | tostring) == $t and (.run_id | IN($b[]) | not))][0].run_id // empty' 2>/dev/null || true)"
        [ -z "$run" ] || break
        sleep 3
      done
    fi
    [ -n "$run" ] || { echo "no run on #$id started in time" >&2; exit 2; }
    echo "run $run"
    "$ROOT/scripts/check-live.sh" --run "$run" || FAILED=1
    # check-token-leak.sh approves the merge request itself, once it has searched every place at the gate. A run a failed check
    # leaves at a gate is cancelled when the pass ends (cleanup).
    "$ROOT/scripts/check-token-leak.sh" --run "$run" --finish || FAILED=1
    "$ROOT/scripts/check-live.sh" --run "$run" || FAILED=1
  else
    "$ROOT/scripts/check-live.sh" --ticket "$id" "${ANSWER[@]}" || FAILED=1
  fi
  step "ticket $want (#$id): GitHub after"
  "$ROOT/scripts/verify-sandbox.sh" "$id"
done

if [ ${#CANCEL[@]} -gt 0 ]; then
  step "cancel"
  "$ROOT/scripts/check-live.sh" --cancel-only || FAILED=1
fi

step "result"
if [ "$FAILED" = 0 ]; then echo "live pass: all checks passed"; else echo "live pass: a check failed"; fi
$KEEP && echo "the sandbox and any unfinished run are left as the pass ended (--keep): cancel the run on its run page, then ./scripts/reset-sandbox.sh puts the sandbox back"
exit "$FAILED"
