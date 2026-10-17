#!/usr/bin/env python3
"""Aggregate every attempt's summary.json into the per-candidate table (proofs 1, 2 and 3). Markdown on stdout."""
import glob
import json
import os
import statistics as st
import sys

data = os.environ.get("AIATM_SPIKE_DATA", os.path.expanduser("~/.cache/harness-bench"))
want = sys.argv[1:]  # optional label filters
rows = {}
for p in sorted(glob.glob(f"{data}/attempts/*/summary.json")):
    d = os.path.dirname(p)
    try:
        s = json.load(open(p))
    except ValueError:
        continue
    if s["label"].startswith("smoke") or (want and not any(s["label"].startswith(w) for w in want)):
        continue
    try:
        ps = json.load(open(f"{d}/ollama-ps.json"))["models"][0]
        s["ctx"], s["gpu_pct"] = ps["context_length"], round(100 * ps["size_vram"] / ps["size"])
    except (OSError, ValueError, IndexError, KeyError):
        s["ctx"] = s["gpu_pct"] = None
    rows.setdefault(s["label"], []).append(s)


def med(xs):
    xs = [x for x in xs if x is not None]
    return round(st.median(xs)) if xs else "-"


print("| Candidate (label) | n | non-empty diff | passes verify | >=3 consecutive valid tool calls | timeouts | median wall s | median turns | median Ollama in tok | median Ollama out tok | max input tok / call | API retries (sum) | ctx | GPU % |")
print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
for label, rs in rows.items():
    n = len(rs)
    print(f"| {label} ({rs[0]['model']}) | {n} | {sum(r['non_empty_diff'] for r in rs)}/{n} | {sum(r['verify_pass'] for r in rs)}/{n} | "
          f"{sum(r['max_consecutive_valid_tool_calls'] >= 3 for r in rs)}/{n} | {sum(r['timed_out'] for r in rs)} | {med(r['wall_s'] for r in rs)} | "
          f"{med(r['cc_turns'] for r in rs)} | {med(r['ollama_input_tokens_sum'] for r in rs)} | {med(r['ollama_output_tokens_sum'] for r in rs)} | "
          f"{max(r['ollama_max_call_input_tokens'] for r in rs)} | {sum(r.get('api_retries') or 0 for r in rs)} | {rs[0]['ctx']} | {rs[0]['gpu_pct']} |")
