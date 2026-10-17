#!/usr/bin/env python3
"""Turn the saved attempt directories into the committed results file (schema in results/SCHEMA.md).
Bulky raw logs, local paths and model prose are dropped; only numbers and booleans are kept.
usage: export-results.py <out.jsonl> [--issue ID] [--label-prefix P ...]"""
import glob
import json
import os
import subprocess
import sys

data = os.environ.get("AIATM_SPIKE_DATA", os.path.expanduser("~/.cache/harness-bench"))
out = sys.argv[1]
args = sys.argv[2:]
issue = args[args.index("--issue") + 1] if "--issue" in args else "truncate-suffix"
skip = ("smoke",)


def version(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[0]
    except (OSError, IndexError, subprocess.TimeoutExpired):
        return None


versions = {"claude_code": version(["claude", "--version"]), "opencode": version(["opencode", "--version"]),
            "pi": version(["pi", "--version"]), "codex": version(["codex", "--version"])}
rows = []
for p in sorted(glob.glob(f"{data}/attempts/*/summary.json")):
    d = os.path.dirname(p)
    try:
        s = json.load(open(p))
    except ValueError:
        continue
    if s["label"].startswith(skip):
        continue
    ps = {}
    try:
        ps = json.load(open(f"{d}/ollama-ps.json"))["models"][0]
    except (OSError, ValueError, IndexError, KeyError):
        pass
    h = s.get("harness", "claude_code")
    rows.append({
        "schema_version": 1, "issue": issue, "harness": h, "harness_version": versions.get(h),
        "harness_mode": ("bare" if s["label"].endswith("-bare") else "full") if h == "claude_code" else None,
        "model": s["model"], "label": s["label"], "attempt": s["attempt"],
        "ollama_context_length": ps.get("context_length"),
        "ollama_gpu_percent": round(100 * ps["size_vram"] / ps["size"]) if ps.get("size") else None,
        "non_empty_diff": s["non_empty_diff"], "verify_pass": s["verify_pass"], "timed_out": s["timed_out"], "exit_code": s["exit_code"],
        "wall_s": s["wall_s"], "turns": s["cc_turns"], "tool_calls": s["tool_calls"], "tool_errors": s["tool_errors"],
        "max_consecutive_valid_tool_calls": s["max_consecutive_valid_tool_calls"], "api_retries": s.get("api_retries"),
        "model_calls": s["ollama_calls"], "input_tokens": s["ollama_input_tokens_sum"] or s["cc_input_tokens"],
        "output_tokens": s["ollama_output_tokens_sum"] or s["cc_output_tokens"],
        "max_call_input_tokens": s["ollama_max_call_input_tokens"], "usage_source": "ollama_via_proxy" if s["ollama_calls"] else "harness_report",
        "files_changed": [f for f in s["files_changed"]],
    })
os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
with open(out, "w") as f:
    for r in rows:
        f.write(json.dumps(r) + "\n")
print(f"{len(rows)} attempts -> {out}", file=sys.stderr)
