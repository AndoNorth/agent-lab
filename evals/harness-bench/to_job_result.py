#!/usr/bin/env python3
"""Proof 4: map one attempt directory onto the spec's adapter output / JobResult shape.
usage: to_job_result.py <attempt-dir>   (needs summary.json, written by run-attempt.sh)"""
import json
import subprocess
import sys

d = sys.argv[1]
s = json.load(open(f"{d}/summary.json"))
ws = f"{d}/ws"
numstat = subprocess.run(["git", "-C", ws, "diff", "--numstat", "HEAD"], capture_output=True, text=True).stdout
files = [{"path": p, "additions": int(a), "deletions": int(r)} for a, r, p in (ln.split("\t") for ln in numstat.splitlines())]
if s["timed_out"]:
    outcome, failure = "failed", {"reason": "timeout", "message": f"harness exceeded the wall clock ({s['wall_s']} s)"}
elif s["exit_code"] != 0 or s["cc_is_error"]:
    outcome, failure = "failed", {"reason": "harness_error", "message": s["final_text"] or f"exit {s['exit_code']}"}
elif not s["non_empty_diff"]:
    outcome, failure = "failed", {"reason": "no_changes", "message": "harness finished and the branch tip does not differ from the base"}
else:
    outcome, failure = "done", None
result = {
    "outcome": outcome, "summary": s["final_text"], **({"failure": failure} if failure else {}),
    # Ollama's own counts (seen through the proxy) are the authority, like the gateway ledger will be.
    "usage": {"input_tokens": s["ollama_input_tokens_sum"], "output_tokens": s["ollama_output_tokens_sum"],
              "requests": s["ollama_calls"], "model": s["model"]},
    "harness_reported_usage": {"input_tokens": s["cc_input_tokens"], "output_tokens": s["cc_output_tokens"]},
    "files_changed": files,
}
print(json.dumps(result, indent=2))
