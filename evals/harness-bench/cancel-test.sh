#!/usr/bin/env bash
# Proof 6: kill Claude Code mid-generation, direct and behind the proxy; check orphans and that the GPU goes idle.
# usage: cancel-test.sh <direct|proxy> <model> [ollama-url, default the throwaway :11435]
# The Ollama log of the throwaway server (no sudo needed) shows whether Ollama saw the client close.
# Run it with nothing else using the GPU.
set -uo pipefail
source "$(dirname "$0")/lib.sh"
MODE="$1"; MODEL="$2"; UP="${3:-http://127.0.0.1:11435}"
PORT=11506; LOG="$DATA/cancel-$MODE.jsonl"; rm -f "$LOG"
WS="$DATA/cancel-ws-$MODE"; rm -rf "$WS"; git clone -q "$DATA/origin.git" "$WS"
if [ "$MODE" = proxy ]; then
  python3 "$SPIKE_DIR/proxy.py" --port $PORT --upstream "$UP" --log "$LOG" --idle-timeout 300 >/dev/null 2>&1 & PX=$!
  sleep 1; BASE="http://127.0.0.1:$PORT/run/cancel-$MODE"
else BASE="$UP"; fi
gpu() { nvidia-smi --query-gpu=utilization.gpu --format=csv,noheader,nounits | head -1; }
LOGMARK=$(wc -l <"$DATA/ollama2.log")
cd "$WS"
env -u ANTHROPIC_AUTH_TOKEN HOME="$DATA/home" CLAUDE_CONFIG_DIR="$DATA/claude-config" ANTHROPIC_BASE_URL="$BASE" ANTHROPIC_API_KEY=ollama \
  ANTHROPIC_MODEL="$MODEL" ANTHROPIC_DEFAULT_HAIKU_MODEL="$MODEL" CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
  setsid claude -p "$(cat "$ISSUE_DIR/ISSUE.md")" --tools Read,Edit,Write,Glob,Grep,Bash --output-format stream-json --verbose --no-session-persistence \
  >"$DATA/cancel-$MODE.out" 2>&1 </dev/null &
CPID=$!
# Wait for generation: the GPU busy for two consecutive samples.
busy=0; for i in $(seq 1 240); do u=$(gpu); if [ "${u:-0}" -ge 60 ]; then busy=$((busy+1)); else busy=0; fi; [ $busy -ge 2 ] && break; sleep 0.5; done
echo "generating after ~$((i/2))s, gpu util ${u}%"
T0=$(date +%s.%N)
kill -TERM -- -"$CPID" 2>/dev/null
# Time until the GPU is idle (below 10% for two samples).
idle=0; for i in $(seq 1 120); do u=$(gpu); if [ "${u:-100}" -lt 10 ]; then idle=$((idle+1)); else idle=0; fi; [ $idle -ge 2 ] && break; sleep 0.25; done
T1=$(date +%s.%N)
sleep 1
ORPH=$(pgrep -g "$CPID" | wc -l)
echo "gpu idle ${i} samples, $(python3 -c "print(round($T1-$T0,1))") s after the kill; processes left in the group: $ORPH"
echo "--- ollama log lines after the kill:"; tail -n +"$((LOGMARK+1))" "$DATA/ollama2.log" | grep -i -E 'abort|cancel|client|context canceled|499' | tail -5
[ "$MODE" = proxy ] && { kill $PX 2>/dev/null; echo "--- proxy log:"; python3 -c "
import json
for l in open('$LOG'):
    r=json.loads(l)
    if r['method']=='POST': print({k:r.get(k) for k in ('client_disconnect','phase','dur','first_byte','resp_bytes','in_tokens','out_tokens')})"; }
