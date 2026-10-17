#!/usr/bin/env python3
"""Proof 9 (decision O4): can the plan step stay a plain chat completion with a repo digest?
Builds a digest (tree, README, files named in the issue), asks the model for a plan over the Anthropic messages shape,
and checks the plan against facts about the real fix. usage: plan-from-digest.py <model> [ollama-url] [out.json]"""
import json
import os
import re
import subprocess
import sys
import time
import urllib.request

model = sys.argv[1]
url = sys.argv[2] if len(sys.argv) > 2 else "http://127.0.0.1:11435"
out = sys.argv[3] if len(sys.argv) > 3 else None
here = os.path.dirname(os.path.abspath(__file__))
idir = os.path.join(here, "issues", os.environ.get("AIATM_ISSUE_ID", "truncate-suffix"))
meta = json.load(open(os.path.join(idir, "issue.json")))
seed = os.path.join(idir, meta["repo_dir"])
issue = open(os.path.join(idir, meta["issue_file"])).read()
tree = subprocess.run(["git", "ls-files"], capture_output=True, text=True, cwd=seed).stdout if os.path.isdir(os.path.join(seed, ".git")) else \
    "\n".join(sorted(os.path.relpath(os.path.join(d, f), seed) for d, _, fs in os.walk(seed) for f in fs if "__pycache__" not in d))
named = sorted(set(re.findall(r"`?((?:[\w-]+/)+[\w.-]+\.py)`?", issue)))  # files named in the issue text
digest = f"## Tree\n{tree}\n\n## README.md\n{open(os.path.join(seed, 'README.md')).read()}\n" + "".join(
    f"\n## {p}\n```python\n{open(os.path.join(seed, p)).read()}```\n" for p in named if os.path.exists(os.path.join(seed, p)))
prompt = f"Ticket:\n{issue}\n\nRepository digest:\n{digest}\n\nWrite a short implementation plan in Markdown: which files to change, what to change in each, and how to verify. Do not write the full code."
body = {"model": model, "max_tokens": 6000, "messages": [{"role": "user", "content": prompt}]}
req = urllib.request.Request(url + "/v1/messages", json.dumps(body).encode(), {"content-type": "application/json", "x-api-key": "ollama", "anthropic-version": "2023-06-01"})
t = time.time()
resp = json.load(urllib.request.urlopen(req, timeout=300))
plan = "".join(b.get("text", "") for b in resp["content"] if b["type"] == "text")
pc = meta["plan_checks"]  # per-issue facts a good plan must state
checks = {
    "names_file": pc["names_file"] in plan,
    "names_symbol": pc["names_symbol"] in plan,
    "mentions_edge_case": bool(re.search(pc["mentions_edge_case"], plan, re.I)),
    "mentions_verify": pc["mentions_verify"] in plan,
}
res = {"model": model, "seconds": round(time.time() - t, 1), "digest_chars": len(digest), "usage": resp.get("usage"), "checks": checks,
       "checks_passed": sum(checks.values()), "plan": plan}
print(json.dumps(res, indent=2))
if out:
    json.dump(res, open(out, "w"), indent=2)
