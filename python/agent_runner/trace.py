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

    def __call__(self, entry: TraceEntry) -> int:
        """Records one entry and returns its seq. Entries beyond the cap are counted but not stored."""
        self._seen += 1
        seq = self._seen
        self.tool_calls += entry.kind == "tool_call"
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
