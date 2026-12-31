"""The neutral tool-call trace every harness adapter maps its own event stream into.

An adapter hands the sink what it saw (kind, tool, category, a one-line summary, the arguments, the
result). The sink numbers it, stamps it, truncates it and redacts secrets from it, so the trace looks
the same whichever harness produced it and no adapter can forget to bound or clean an entry.
The runner keeps the full trace with the job (`trace.jsonl`) and serves it on demand.
"""

import json
import re
import time
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

Kind = Literal["tool_call", "tool_result", "text"]
Category = Literal["read", "edit", "write", "bash", "search", "other"]

MAX_ARG_CHARS = 500
MAX_RESULT_CHARS = 2000
MAX_SUMMARY_CHARS = 160
MAX_ENTRIES = 500

# Tokens and keys that must never land in a trace, whatever the tool printed.
_SECRET_PATTERNS = [
    re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{16,}"),
    re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{16,}"),
]


class TraceEntry(BaseModel):
    seq: int = 0
    kind: Kind
    tool: str | None = None
    category: Category | None = None
    summary: str = ""
    args: dict | None = None
    result: str | None = None
    ok: bool | None = None
    ts: float = 0.0
    # A tool_result names the seq of the tool_call it answers, so a viewer can put them in one row.
    ref: int | None = None


class Redactor:
    """Replaces known secret values and well-known token shapes with `***`."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        # A short value would blank out ordinary text, so only values of some length count as secrets.
        self._secrets = sorted({s for s in secrets if s and len(s) >= 8}, key=len, reverse=True)

    def __call__(self, text: str) -> str:
        for secret in self._secrets:
            text = text.replace(secret, "***")
        for pattern in _SECRET_PATTERNS:
            text = pattern.sub(
                lambda m: "***" if m.lastindex is None else f"{m.group(1)} ***", text
            )
        return text


def truncate(text: str, limit: int) -> str:
    return (
        text if len(text) <= limit else f"{text[:limit]}... [{len(text) - limit} more characters]"
    )


def _bound_args(args: dict, redact: Callable[[str], str]) -> dict:
    out = {}
    for key, value in args.items():
        text = value if isinstance(value, str) else json.dumps(value, default=str)
        out[str(key)] = truncate(redact(text), MAX_ARG_CHARS)
    return out


MAX_TOOL_USE_KEYS = 50
_KEY_CHARS = 80
GROUPS = ("calls", "errors", "refused", "skills", "agents", "scripts")
_GUARD = re.compile(r"Matched pattern: (.+?)\. Do not retry", re.S)
_SCRIPT = re.compile(r"(?:^|[\s;&|(])((?:\./)?\.claude/[\w./-]+\.sh)\b")
_AGENT_TOOLS = ("Task", "Agent")


def _cap(counts: dict[str, int]) -> dict[str, int]:
    """Keeps the largest keys and sums the rest under `other`, so a long session cannot grow the record."""
    if len(counts) <= MAX_TOOL_USE_KEYS:
        return counts
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    kept = dict(ranked[:MAX_TOOL_USE_KEYS])
    kept["other"] = kept.get("other", 0) + sum(n for _, n in ranked[MAX_TOOL_USE_KEYS:])
    return kept


def merge_tool_use(a: dict | None, b: dict | None) -> dict | None:
    """The sum of two jobs' `tool_use` maps, for a step that ran two sessions."""
    if a is None or b is None:
        return a or b
    out: dict = {}
    for group in GROUPS:
        keys = dict(a.get(group) or {})
        for key, n in (b.get(group) or {}).items():
            keys[key] = keys.get(key, 0) + n
        out[group] = _cap(keys)
    if a.get("refused_partial") or b.get("refused_partial"):
        out["refused_partial"] = True
    return out


class ToolUse:
    """What one job's tools did: calls and errors by tool, refusals by rule, and skill, agent and script use.

    Counted as entries arrive, so it sees every call past the trace's entry cap and outlives the trace.
    """

    def __init__(self, redact: Callable[[str], str]) -> None:
        self._redact = redact
        self._counts: dict[str, dict[str, int]] = {g: {} for g in GROUPS}
        # Stays true until the session's result line says what the allow list refused.
        self.refused_partial = True

    def _add(self, group: str, key: str) -> None:
        key = truncate(self._redact(" ".join(key.split())), _KEY_CHARS)
        self._counts[group][key] = self._counts[group].get(key, 0) + 1

    def call(self, tool: str, args: dict) -> None:
        self._add("calls", tool)
        if tool == "Skill" and args.get("skill"):
            self._add("skills", str(args["skill"]))
        elif tool in _AGENT_TOOLS and args.get("subagent_type"):
            self._add("agents", str(args["subagent_type"]))
        elif tool == "Bash":
            match = _SCRIPT.search(str(args.get("command") or ""))
            if match:
                self._add("scripts", match.group(1).removeprefix("./"))

    def result(self, tool: str | None, ok: bool | None, text: str | None) -> None:
        if ok is False:
            self._add("errors", tool or "tool")
        match = _GUARD.search(text or "")
        if match:
            self._add("refused", f"guard:{match.group(1).strip()}")

    def allow_refused(self, denials: list[dict] | None) -> None:
        """Counts the allow list's refusals from the result line's `permission_denials`. None: the line had no such field."""
        if denials is None:
            return
        self.refused_partial = False
        for denial in denials:
            tool = str((denial or {}).get("tool_name") or "tool")
            command = str(((denial or {}).get("tool_input") or {}).get("command") or "").split()
            rule = f"allow:{tool}({command[0]})" if tool == "Bash" and command else f"allow:{tool}"
            self._add("refused", rule)

    def snapshot(self) -> dict:
        out: dict = {g: _cap(dict(c)) for g, c in self._counts.items()}
        if self.refused_partial:
            out["refused_partial"] = True
        return out


class TraceSink:
    """Collects the entries of one job and appends each to `path` as it arrives, so a viewer can follow a live job."""

    def __init__(
        self,
        path: Path | None = None,
        redact: Callable[[str], str] | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._path = path
        self._redact = redact or Redactor()
        self._clock = clock
        self.entries: list[TraceEntry] = []
        self._seen = 0
        self.tool_calls = 0
        self.tool_use = ToolUse(self._redact)

    def __call__(self, entry: TraceEntry) -> int:
        """Records one entry and returns its seq. Entries beyond the cap are counted but not stored."""
        self._seen += 1
        seq = self._seen
        self.tool_calls += entry.kind == "tool_call"
        if entry.kind == "tool_call":
            self.tool_use.call(entry.tool or "tool", entry.args or {})
        elif entry.kind == "tool_result":
            self.tool_use.result(entry.tool, entry.ok, entry.result)
        if seq > MAX_ENTRIES:
            return seq
        clean = entry.model_copy(
            update={
                "seq": seq,
                "ts": round(self._clock(), 3),
                "summary": truncate(
                    self._redact(" ".join(entry.summary.split())), MAX_SUMMARY_CHARS
                ),
                "args": _bound_args(entry.args, self._redact) if entry.args is not None else None,
                "result": truncate(self._redact(entry.result), MAX_RESULT_CHARS)
                if entry.result is not None
                else None,
            }
        )
        self.entries.append(clean)
        if self._path is not None:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._path.open("a") as handle:
                handle.write(clean.model_dump_json() + "\n")
        return seq


def read_trace(path: Path) -> list[TraceEntry]:
    """The entries of a trace file. A line cut short by a crash, or one that is not an entry, is skipped."""
    if not path.is_file():
        return []
    entries = []
    for line in path.read_text(errors="replace").splitlines():
        try:
            entries.append(TraceEntry.model_validate_json(line))
        except ValueError:
            continue
    return entries
