#!/usr/bin/env bash
# ollama-private.sh
#
# Runs a private Ollama for the live profile, with the context length the harness needs, beside the host's own
# Ollama. The host's Ollama usually keeps its default context of 4096, which makes the model answer without
# seeing the task, and the plan call and Claude Code cannot set a context per request. This one has
# OLLAMA_CONTEXT_LENGTH=32768, listens on 127.0.0.1:11500 and reads the same model files, so nothing is pulled.
# It never starts, stops or reconfigures anything on port 11434, and `stop` ends only the process that `start` made.
#
# Usage:
#   ./scripts/ollama-private.sh start|stop|status
#   AIATM_OLLAMA=host AIATM_OLLAMA_HOST_PORT=11500 ./scripts/stack.sh live up      # the live stacks then use it
#
# Environment:
#   AIATM_OLLAMA_PRIVATE_PORT     default 11500 (11434 is refused)
#   OLLAMA_CONTEXT_LENGTH   default 32768
#   OLLAMA_MODELS           the model store, default the first that exists of /usr/share/ollama/.ollama/models
#                           (the system service's) and ~/.ollama/models. It is only read: OLLAMA_NOPRUNE is set
#                           and a pull needs write access to it, so pull with the host's own Ollama.
# The process id and the log are in stacks/.ollama-private-<port>.pid and .log (gitignored).

set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${AIATM_OLLAMA_PRIVATE_PORT:-11500}"
CTX="${OLLAMA_CONTEXT_LENGTH:-32768}"
PID_FILE="$ROOT/stacks/.ollama-private-$PORT.pid"
LOG_FILE="$ROOT/stacks/.ollama-private-$PORT.log"
[[ "$PORT" =~ ^[0-9]+$ ]] && [ "$PORT" != 11434 ] || { echo "refusing: AIATM_OLLAMA_PRIVATE_PORT must be a number other than 11434, the host's own Ollama" >&2; exit 2; }

models_dir() {
  local d
  for d in "${OLLAMA_MODELS:-}" /usr/share/ollama/.ollama/models "$HOME/.ollama/models"; do
    [ -n "$d" ] && [ -d "$d/manifests" ] && [ -n "$(ls -A "$d/manifests" 2>/dev/null)" ] && { echo "$d"; return; }
  done
}

# True when the process in the pid file is a `ollama serve` that start made.
ours() {
  local pid
  [ -f "$PID_FILE" ] || return 1
  pid="$(cat "$PID_FILE")"
  [ -r "/proc/$pid/cmdline" ] && tr '\0' ' ' <"/proc/$pid/cmdline" | grep -q 'ollama serve'
}
answers() { curl -fs -m 2 "http://127.0.0.1:$PORT/api/version" >/dev/null 2>&1; }

case "${1:-}" in
  status)
    if ours && answers; then echo "private ollama is running on 127.0.0.1:$PORT (pid $(cat "$PID_FILE"), context $CTX)"
    elif answers; then echo "something else answers on 127.0.0.1:$PORT, not a private ollama of this script"; exit 1
    else echo "private ollama is not running on 127.0.0.1:$PORT"; exit 1; fi
    ;;
  start)
    if ours && answers; then echo "private ollama already running on 127.0.0.1:$PORT (pid $(cat "$PID_FILE")), leaving it as it is"; exit 0; fi
    answers && { echo "refusing: something else already answers on 127.0.0.1:$PORT" >&2; exit 1; }
    command -v ollama >/dev/null || { echo "ollama is not installed" >&2; exit 1; }
    dir="$(models_dir)"
    [ -n "$dir" ] || { echo "no Ollama model store found: set OLLAMA_MODELS" >&2; exit 1; }
    OLLAMA_HOST="127.0.0.1:$PORT" OLLAMA_CONTEXT_LENGTH="$CTX" OLLAMA_MODELS="$dir" OLLAMA_NOPRUNE=1 OLLAMA_KEEP_ALIVE=30m \
      setsid nohup ollama serve >"$LOG_FILE" 2>&1 </dev/null &
    echo $! >"$PID_FILE"
    for _ in $(seq 1 30); do answers && break; sleep 1; done
    answers || { echo "private ollama did not answer on 127.0.0.1:$PORT, see $LOG_FILE" >&2; kill "$(cat "$PID_FILE")" 2>/dev/null || true; rm -f "$PID_FILE"; exit 1; }
    echo "private ollama started on 127.0.0.1:$PORT (pid $(cat "$PID_FILE"), context $CTX, models $dir)"
    ;;
  stop)
    if ours; then
      pid="$(cat "$PID_FILE")"
      kill "$pid"
      for _ in $(seq 1 20); do kill -0 "$pid" 2>/dev/null || break; sleep 0.5; done
      rm -f "$PID_FILE"
      echo "private ollama stopped (pid $pid)"
    else
      rm -f "$PID_FILE"
      echo "no private ollama of this script is running on 127.0.0.1:$PORT, nothing stopped"
    fi
    ;;
  *) sed -n '2,/^set -euo/p' "${BASH_SOURCE[0]}" | sed '$d' | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
esac
