#!/usr/bin/env bash
# Start the pass-through proxy in the background (pid in $DATA/proxy.pid). Extra args go to proxy.py.
source "$(dirname "$0")/lib.sh"
[ -e "$DATA/proxy.pid" ] && kill "$(cat "$DATA/proxy.pid")" 2>/dev/null
mkdir -p "$DATA/req-dumps"
nohup python3 "$SPIKE_DIR/proxy.py" --port "$AIATM_PROXY_PORT" --upstream "$AIATM_OLLAMA_URL" --log "$DATA/proxy.jsonl" \
  --control "$DATA/proxy-control.json" --dump-dir "$DATA/req-dumps" "$@" >"$DATA/proxy.stderr" 2>&1 &
echo $! >"$DATA/proxy.pid"
sleep 1; cat "$DATA/proxy.stderr"
