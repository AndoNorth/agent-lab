#!/usr/bin/env bash
# Run N attempts per candidate (proof 2 and 3), one candidate at a time (one GPU).
# usage: run-matrix.sh <mode: bare|full> <attempts> <candidate>...
# candidate = <model-tag>=<label>[@<ollama-url>]   e.g. falanx-qwen-coder-16k=qc16k  gemma4:latest=g4@http://127.0.0.1:11435
# A candidate is dropped after 3 attempts with no non-empty diff (time box); that is recorded in the results file.
set -uo pipefail
source "$(dirname "$0")/lib.sh"
MODE="$1"; ATTEMPTS="$2"; shift 2
RESULTS="$DATA/results-$MODE.jsonl"
for cand in "$@"; do
  spec="${cand%%@*}"; url="${cand#*@}"; [ "$url" = "$cand" ] && url="http://127.0.0.1:11434"
  model="${spec%%=*}"; label="${spec#*=}-${AIATM_HARNESS_LABEL:-$MODE}"
  # Unload everything from the shared GPU before each candidate.
  for u in http://127.0.0.1:11434 http://127.0.0.1:11435; do
    for m in $(curl -s "$u/api/ps" 2>/dev/null | python3 -c 'import sys,json; print(" ".join(m["name"] for m in json.load(sys.stdin)["models"]))' 2>/dev/null); do
      curl -s "$u/api/generate" -d "{\"model\":\"$m\",\"keep_alive\":0}" >/dev/null
    done
  done
  AIATM_OLLAMA_URL="$url" "$SPIKE_DIR/start-proxy.sh" >/dev/null
  empty=0
  for n in $(seq 1 "$ATTEMPTS"); do
    echo "== $label attempt $n ($(date +%T))" >&2
    AIATM_HARNESS="${AIATM_HARNESS:-claude_code}" AIATM_CC_MODE="$MODE" AIATM_OLLAMA_URL="$url" "$SPIKE_DIR/run-attempt.sh" "$model" "$label" "$n" | tail -1 >>"$RESULTS"
    # Ollama's view of this model while loaded: context length and GPU share.
    curl -s "$url/api/ps" >"$DATA/attempts/$label-$n/ollama-ps.json"
    tail -1 "$RESULTS" | python3 -c 'import sys,json; r=json.loads(sys.stdin.read()); sys.exit(0 if r["non_empty_diff"] else 1)' || empty=$((empty+1))
    if [ "$n" -ge 3 ] && [ "$empty" -ge 3 ]; then echo "{\"label\":\"$label\",\"dropped\":\"3 attempts, 0 non-empty diffs\"}" >>"$RESULTS"; break; fi
  done
done
