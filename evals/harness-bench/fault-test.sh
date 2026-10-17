#!/usr/bin/env bash
# Proof 7: what Claude Code does when the base URL answers 429 or a terminal 4xx, plus header and path-prefix checks.
# Uses its own proxy on :11501 with fault injection and no model, so it does not use the GPU.
# usage: fault-test.sh <status> [retry_after] [error_type]   (status "pass" = no fault, to check headers and the prefix)
set -uo pipefail
source "$(dirname "$0")/lib.sh"
STATUS="$1"; RA="${2:-}"; ETYPE="${3:-}"
PORT="${AIATM_FAULT_PORT:-11501}"; LOG="$DATA/fault-$STATUS${RA:+-ra$RA}.jsonl"; CTL="$DATA/fault-control-$PORT.json"
rm -f "$LOG"
if [ -n "${AIATM_FAULT_JSON:-}" ]; then echo "$AIATM_FAULT_JSON" >"$CTL"
elif [ "$STATUS" = pass ]; then echo '{"mode":"pass"}' >"$CTL"
else python3 - "$STATUS" "$RA" "$ETYPE" >"$CTL" <<'PY'
import json,sys
s,ra,et=sys.argv[1:4]
d={"mode":"status","status":int(s)}
if ra: d["retry_after"]=int(ra)
if et: d["error_type"]=et
print(json.dumps(d))
PY
fi
python3 "$SPIKE_DIR/proxy.py" --port $PORT --upstream "$AIATM_OLLAMA_URL" --log "$LOG" --control "$CTL" --idle-timeout "${AIATM_FAULT_IDLE_S:-300}" >/dev/null 2>&1 &
PX=$!; sleep 1
WS="$DATA/fault-ws"; rm -rf "$WS"; mkdir -p "$WS"; cd "$WS"
START=$(date +%s.%N)
env -u ANTHROPIC_AUTH_TOKEN HOME="$DATA/home" CLAUDE_CONFIG_DIR="$DATA/claude-config" \
  ANTHROPIC_BASE_URL="http://127.0.0.1:$PORT/run/fault-test" ANTHROPIC_API_KEY=ollama \
  ANTHROPIC_MODEL="${AIATM_FAULT_MODEL:-falanx-qwen-coder-16k}" ANTHROPIC_DEFAULT_HAIKU_MODEL="${AIATM_FAULT_MODEL:-falanx-qwen-coder-16k}" \
  ANTHROPIC_CUSTOM_HEADERS=$'X-Run-Id: run-42\nX-Job-Id: job-7' CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
  timeout --signal=TERM --kill-after=5 "${AIATM_FAULT_TIMEOUT_S:-240}" \
  claude -p "say hi" --bare ${AIATM_FAULT_CLAUDE_FLAGS:-} --output-format json --no-session-persistence >"$DATA/fault-$STATUS${RA:+-ra$RA}.out" 2>"$DATA/fault-$STATUS${RA:+-ra$RA}.err" </dev/null
RC=$?
END=$(date +%s.%N)
kill $PX 2>/dev/null
python3 - "$LOG" "$STATUS" "$RA" "$RC" "$START" "$END" "$DATA/fault-$STATUS${RA:+-ra$RA}.out" <<'PY'
import json,sys
log,status,ra,rc,s,e,out=sys.argv[1:8]
rows=[json.loads(l) for l in open(log)] if True else []
msgs=[r for r in rows if "/v1/messages" in r["path"] and r["method"]=="POST"]
res=""
try: res=json.load(open(out))
except Exception: res=open(out).read()[:200]
print(json.dumps({"fault":status,"retry_after":ra,"claude_exit":int(rc),"elapsed_s":round(float(e)-float(s),1),
  "model_requests_seen":len(msgs),"request_gaps_s":[round(b["ts"]-a["ts"],1) for a,b in zip(msgs,msgs[1:])],
  "x_headers_seen":sorted({k for r in msgs for k in r["x_headers"] if k in("x-run-id","x-job-id")}),
  "x_run_id_value":msgs[0]["x_headers"].get("x-run-id") if msgs else None,
  "run_id_from_path":msgs[0]["run_id"] if msgs else None,
  "result_is_error":res.get("is_error") if isinstance(res,dict) else None,
  "result_text":(res.get("result") if isinstance(res,dict) else res)[:200]}))
PY
