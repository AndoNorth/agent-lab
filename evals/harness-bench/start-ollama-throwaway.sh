#!/usr/bin/env bash
# Throwaway Ollama on :11435 with a raised default context, reading the host's model store.
# Mirrors what the compose `ollama` service will do (OLLAMA_CONTEXT_LENGTH) without touching the host service.
source "$(dirname "$0")/lib.sh"
CTX="${1:-32768}"
[ -e "$DATA/ollama2.pid" ] && kill "$(cat "$DATA/ollama2.pid")" 2>/dev/null && sleep 3
OLLAMA_HOST=127.0.0.1:11435 OLLAMA_MODELS=/usr/share/ollama/.ollama/models OLLAMA_CONTEXT_LENGTH="$CTX" \
  OLLAMA_KEEP_ALIVE=2m OLLAMA_NUM_PARALLEL=1 nohup ollama serve >"$DATA/ollama2.log" 2>&1 &
echo $! >"$DATA/ollama2.pid"
sleep 4; curl -s http://127.0.0.1:11435/api/version
