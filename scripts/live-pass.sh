#!/usr/bin/env bash
# live-pass.sh
#
# One command for a live pass on the sandbox repo, from a clean sandbox to a clean sandbox:
#   1. a private Ollama with a 32768 context (scripts/ollama-private.sh), unless --host-ollama
#   2. scripts/reset-sandbox.sh, so every ticket is agent:ready with no comment of the agent and no agent/* branch
#   3. scripts/stack.sh live up (the stacks are left running when the pass ends, --down stops them)
#   4. for each ticket: what GitHub holds before, then scripts/check-live.sh, which starts the run through the
#      product's own API, answers questions only with --answer (otherwise a person answers on the run page),
#      approves both gates and compares each step with GitHub, then what GitHub holds after (scripts/verify-sandbox.sh)
#   5. scripts/reset-sandbox.sh again, unless --keep, and the private Ollama is stopped if this script started it
# It spends only local inference and writes only to the sandbox repo named by AIATM_GITHUB_REPO.
#
# Usage:
#   ./scripts/live-pass.sh [--ticket KEY|NUMBER]... [--answer] [--keep] [--down] [--host-ollama] [--cancel]
#
#   --ticket       a ticket to run, by key (BUG-403) or issue number, repeatable, in order. Default BUG-403.
#                  BUG-404 is the vague one that asks questions: add --answer, or answer on its run page
#   --answer       answer clarifying questions with AIATM_ANSWER_TEXT (see check-live.sh)
#   --keep         leave the sandbox as the pass ended, to look at it, instead of resetting it
#   --down         stop the three stacks at the end
#   --host-ollama  use the host's Ollama on AIATM_OLLAMA_HOST_PORT (default 11434) instead of a private one. It is
#                  not touched, so it needs OLLAMA_CONTEXT_LENGTH=32768 itself
#   --cancel       also run check-live.sh's cancel check on a second ticket
#
# An isolated copy of the stacks (AIATM_STACK_SUFFIX and the ports, see docs/dev-env-setup.md) is used as given:
# set AIATM_N8N_URL and AIATM_WRAPPER_PORT to match. Exit status is 1 when a check failed.

set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$ROOT/scripts/lib/n8n.sh"

TICKETS=()
ANSWER=()
KEEP=false
DOWN=false
HOST_OLLAMA=false
CANCEL=()
while [ $# -gt 0 ]; do
  case "$1" in
    --ticket) TICKETS+=("${2:?--ticket needs a key or number}"); shift 2 ;;
    --answer) ANSWER=(--answer); shift ;;
    --keep) KEEP=true; shift ;;
    --down) DOWN=true; shift ;;
    --host-ollama) HOST_OLLAMA=true; shift ;;
    --cancel) CANCEL=(--cancel); shift ;;
    *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
done
[ ${#TICKETS[@]} -gt 0 ] || TICKETS=(BUG-403)

OLLAMA_STARTED=false
cleanup() {
  local rc=$?
  $KEEP || "$ROOT/scripts/reset-sandbox.sh" || rc=1
  if $OLLAMA_STARTED; then "$ROOT/scripts/ollama-private.sh" stop || true; fi
  $DOWN && "$ROOT/scripts/stack.sh" live down || true
  exit "$rc"
}
trap cleanup EXIT

step() { echo; echo "== $*"; }

if $HOST_OLLAMA; then
  export AIATM_OLLAMA=host
else
  step "private ollama"
  export AIATM_OLLAMA=host AIATM_OLLAMA_HOST_PORT="${AIATM_OLLAMA_PRIVATE_PORT:-11500}"
  if "$ROOT/scripts/ollama-private.sh" status >/dev/null 2>&1; then echo "already running, left alone"; else OLLAMA_STARTED=true; fi
  "$ROOT/scripts/ollama-private.sh" start
  # One relay per port is enough: another copy of the stacks may already forward this port to the private Ollama.
  if (ss -ltn 2>/dev/null | awk '{print $4}' | grep -qx "${AIATM_OLLAMA_RELAY_BIND:-172.17.0.1}:$AIATM_OLLAMA_HOST_PORT"); then export AIATM_OLLAMA_RELAY="${AIATM_OLLAMA_RELAY:-skip}"; fi
fi

step "reset the sandbox"
"$ROOT/scripts/reset-sandbox.sh"

step "live stack up"
"$ROOT/scripts/stack.sh" live up
n8n_load_config

FAILED=0
for want in "${TICKETS[@]}"; do
  # The Start page's list of ready tickets is the product's own view, so it also resolves a key to an issue number.
  id="$(curl -s -m 30 "$AIATM_N8N_URL/webhook/tickets" | jq -r --arg w "$want" '[.[] | select(.id == $w or .key == $w or (.title | startswith($w + ":")))][0].id // empty')"
  [ -n "$id" ] || { echo "no ready ticket $want on the Start page (is the sandbox seeded and reset?)" >&2; exit 2; }
  step "ticket $want (#$id): GitHub before"
  "$ROOT/scripts/verify-sandbox.sh" "$id"
  step "ticket $want (#$id): the run"
  "$ROOT/scripts/check-live.sh" --ticket "$id" "${ANSWER[@]}" || FAILED=1
  step "ticket $want (#$id): GitHub after"
  "$ROOT/scripts/verify-sandbox.sh" "$id"
done

if [ ${#CANCEL[@]} -gt 0 ]; then
  step "cancel"
  "$ROOT/scripts/check-live.sh" --cancel-only || FAILED=1
fi

step "result"
if [ "$FAILED" = 0 ]; then echo "live pass: all checks passed"; else echo "live pass: a check failed"; fi
$KEEP && echo "the sandbox is left as the pass ended (--keep): ./scripts/reset-sandbox.sh puts it back"
exit "$FAILED"
