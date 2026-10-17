#!/usr/bin/env python3
"""Summarise one attempt directory into one JSON object (printed, and the caller saves it)."""
import json
import os
import sys

out, model, label, n = sys.argv[1:5]
data = os.environ.get("AIATM_SPIKE_DATA", os.path.expanduser("~/.cache/harness-bench"))


def read(name, default=""):
    try:
        return open(os.path.join(out, name)).read()
    except OSError:
        return default


events = []
for ln in read("stream.jsonl").splitlines():
    try:
        events.append(json.loads(ln))
    except ValueError:
        pass

harness = os.environ.get("AIATM_HARNESS", "claude_code")
# Normalised view of the harness's own event stream: ordered tool calls as (ok, kind), final text, reported usage.
tool_seq, final_text, hu, turns, retries, errored = [], "", {}, None, 0, None
KIND = {"Read": "read", "Edit": "edit", "Write": "edit", "Bash": "test", "read": "read", "edit": "edit", "write": "edit", "bash": "test",
        "glob": "read", "grep": "read"}
if harness == "claude_code":
    calls, results = [], {}
    for e in events:
        msg = e.get("message")
        for b in ((msg.get("content") or []) if isinstance(msg, dict) and isinstance(msg.get("content"), list) else []):
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use" and e.get("type") == "assistant":
                calls.append((b["id"], b["name"]))
            elif b.get("type") == "tool_result":
                results[b["tool_use_id"]] = bool(b.get("is_error"))
    tool_seq = [(cid in results and not results[cid], KIND.get(name, name)) for cid, name in calls]
    res = next((e for e in reversed(events) if e.get("type") == "result"), {})
    u = res.get("usage") or {}
    final_text, turns, errored = res.get("result") or "", res.get("num_turns"), res.get("is_error")
    hu = {"input_tokens": u.get("input_tokens"), "output_tokens": u.get("output_tokens"), "cost_usd": res.get("total_cost_usd"),
          "subtype": res.get("subtype"), "duration_ms": res.get("duration_ms")}
    retries = sum(1 for e in events if e.get("subtype") == "api_retry")
elif harness == "opencode":
    tin = tout = steps = 0
    for e in events:
        p = e.get("part") or {}
        if e.get("type") == "tool_use":
            st = (p.get("state") or {}).get("status")
            tool_seq.append((st == "completed" and p.get("tool") != "invalid", KIND.get(p.get("tool"), p.get("tool"))))
        elif e.get("type") == "text":
            final_text = p.get("text") or final_text
        elif e.get("type") == "step_finish":
            steps += 1
            t = p.get("tokens") or {}
            tin, tout = tin + (t.get("input") or 0), tout + (t.get("output") or 0)
    hu, turns = {"input_tokens": tin, "output_tokens": tout}, steps
elif harness == "pi":
    tin = tout = 0
    ended = {}
    for e in events:
        if e.get("type") == "tool_execution_end":
            ended[e.get("toolCallId")] = bool(e.get("isError"))
        if e.get("type") == "tool_execution_start":
            tool_seq.append((None, KIND.get(e.get("toolName"), e.get("toolName")), e.get("toolCallId")))
        if e.get("type") == "turn_end":
            msg = e.get("message") or {}
            u = msg.get("usage") or {}
            tin, tout = tin + (u.get("input") or 0), tout + (u.get("output") or 0)
            txt = "".join(c.get("text", "") for c in (msg.get("content") or []) if isinstance(c, dict) and c.get("type") == "text")
            final_text = txt or final_text
        if e.get("type") == "auto_retry_start":
            retries += 1
    tool_seq = [(not ended.get(t[2], True), t[1]) for t in tool_seq]
    turns = sum(1 for e in events if e.get("type") == "turn_end")
    hu = {"input_tokens": tin, "output_tokens": tout}
elif harness == "codex":
    for e in events:
        it = e.get("item") or {}
        if e.get("type") == "item.completed":
            if it.get("type") == "command_execution":
                tool_seq.append((it.get("exit_code") in (0, None), "test" if "pytest" in (it.get("command") or "") else "read"))
            elif it.get("type") == "file_change":
                tool_seq.append((it.get("status") == "completed", "edit"))
            elif it.get("type") == "agent_message":
                final_text = it.get("text") or final_text
        if e.get("type") == "turn.completed":
            u = e.get("usage") or {}
            hu = {"input_tokens": (hu.get("input_tokens") or 0) + (u.get("input_tokens") or 0),
                  "output_tokens": (hu.get("output_tokens") or 0) + (u.get("output_tokens") or 0)}
        if e.get("type") == "turn.failed":
            errored = True

valid_run = best = 0
kinds = set()
for ok, kind in [t[:2] for t in tool_seq]:
    if ok:
        valid_run += 1
        best = max(best, valid_run)
        kinds.add(kind)
    else:
        valid_run = 0
res = {"subtype": hu.get("subtype"), "total_cost_usd": hu.get("cost_usd"), "duration_ms": hu.get("duration_ms")}
u = hu
times = read("times").split()
wall = round(float(times[1]) - float(times[0]), 1) if len(times) == 2 else None

# Ollama-reported numbers from the proxy log, for this run id.
run_id = f"{label}-{n}"
px = []
try:
    for ln in open(os.path.join(data, "proxy.jsonl")):
        try:
            r = json.loads(ln)
        except ValueError:
            continue  # a line cut short by a proxy restart
        # The run id repeats across reruns, so also bound by the attempt's time window.
        in_window = len(times) == 2 and float(times[0]) - 1 <= r.get("ts", 0) <= float(times[1]) + 5
        if r.get("run_id") == run_id and any(x in r.get("path", "") for x in ("/v1/messages", "/chat/completions", "/responses")) and in_window:
            px.append(r)
except OSError:
    pass
model_calls = [r for r in px if r.get("method") == "POST" and "count_tokens" not in r.get("path", "")]
status_counts = {}
for r in model_calls:
    status_counts[str(r.get("status"))] = status_counts.get(str(r.get("status")), 0) + 1

# Ignore bytecode and caches that running pytest leaves behind; keep real file changes only.
changed = [ln for ln in read("status.txt").splitlines() if "__pycache__" not in ln and ".pytest_cache" not in ln]
status = "\n".join(changed)
summary = {
    "model": model, "label": label, "attempt": int(n),
    "exit_code": int(read("exit_code", "-1").strip() or -1),
    "wall_s": wall,
    "timed_out": read("exit_code").strip() in ("124", "137"),
    "non_empty_diff": bool(status),
    "files_changed": [ln[3:] for ln in changed],
    "api_retries": retries,
    "verify_pass": read("verify_exit").strip() == "0" and bool(status),
    "harness": harness,
    "tool_calls": len(tool_seq),
    "tool_errors": sum(1 for t in tool_seq if not t[0]),
    "max_consecutive_valid_tool_calls": best,
    "tool_kinds_ok": sorted(kinds),
    "cc_turns": turns,
    "cc_subtype": res.get("subtype"),
    "cc_is_error": errored,
    "cc_input_tokens": u.get("input_tokens"),
    "cc_output_tokens": u.get("output_tokens"),
    "cc_cost_usd": res.get("total_cost_usd"),
    "cc_duration_ms": res.get("duration_ms"),
    "ollama_calls": len(model_calls),
    "ollama_status_counts": status_counts,
    "ollama_input_tokens_sum": sum(r.get("in_tokens") or 0 for r in model_calls),
    "ollama_output_tokens_sum": sum(r.get("out_tokens") or 0 for r in model_calls),
    "ollama_max_call_input_tokens": max([r.get("in_tokens") or 0 for r in model_calls] or [0]),
    "ollama_first_byte_max_s": max([r.get("first_byte") or 0 for r in model_calls] or [0]),
    "final_text": final_text[:300],
}
print(json.dumps(summary))
