#!/usr/bin/env bash
# Rebuild every attempt's summary.json from the saved attempt directories (after changing summarize.py).
source "$(dirname "$0")/lib.sh"
for d in "$DATA"/attempts/*/; do
  name=$(basename "$d"); case "$name" in smoke-*) continue;; esac
  [ -s "$d/stream.jsonl" ] || continue
  label="${name%-*}"; n="${name##*-}"
  model=$(python3 -c "import json;print(json.load(open('$d/summary.json'))['model'])" 2>/dev/null || echo "?")
  AIATM_HARNESS=$(cat "$d/harness" 2>/dev/null || echo claude_code) python3 "$SPIKE_DIR/summarize.py" "$d" "$model" "$label" "$n" >"$d/summary.json.new" && mv "$d/summary.json.new" "$d/summary.json"
done
