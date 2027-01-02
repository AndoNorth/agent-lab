"""The metrics database: one SQLite file the wrapper keeps as an index of each run's `run.json`.

`run.json` is the record and this file is an index of it. The worker asks the wrapper to index a run each time it
writes the run's record, and `python -m ticket_agent.metrics rebuild` refills the file from the runner's artifact
store. A run still in flight is read from its live view. The metric groups, their sources and the rules every value
follows are in docs/system-design/metrics.md.
"""

import argparse
import asyncio
import json
import logging
import math
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from n8n_integration.errors import IntegrationError
from n8n_integration.gateway import GatewayCaller
from n8n_integration.runner import JobRunner
from ticket_agent.loop_kinds import classify_rows

log = logging.getLogger(__name__)

# The tables are an index of `run.json`, so a change to them bumps this, drops them and rebuilds them from the
# artifact store instead of migrating rows.
SCHEMA_VERSION = 4

SCHEMA = """
CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  ticket_id TEXT,
  ticket_key TEXT,
  owner TEXT,
  pipeline TEXT,
  outcome TEXT NOT NULL,
  started_at TEXT,
  recorded_at TEXT NOT NULL,
  recorded_ts REAL NOT NULL,
  tokens INTEGER NOT NULL,
  cost_usd REAL NOT NULL,
  send_backs INTEGER NOT NULL,
  question_rounds INTEGER NOT NULL,
  retried INTEGER NOT NULL,
  steps_complete INTEGER NOT NULL,
  project TEXT NOT NULL,
  workspace_build TEXT,
  target TEXT
);
CREATE INDEX runs_recorded ON runs (recorded_ts);
CREATE TABLE steps (
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  step TEXT NOT NULL,
  iteration INTEGER NOT NULL,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL,
  started_at TEXT,
  duration_ms INTEGER,
  tokens INTEGER NOT NULL,
  cost_usd REAL,
  last_error TEXT,
  error_kind TEXT,
  job_id TEXT,
  model TEXT,
  input_tokens INTEGER,
  output_tokens INTEGER,
  ledger_input_tokens INTEGER,
  ledger_output_tokens INTEGER,
  ledger_estimated INTEGER,
  workspace_build TEXT,
  agent TEXT,
  loop_kind TEXT,
  feedback TEXT,
  answers TEXT,
  cause TEXT,
  retry_tokens INTEGER NOT NULL,
  retry_errors TEXT,
  PRIMARY KEY (run_id, seq)
);
CREATE TABLE workspace_events (
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  rule TEXT NOT NULL,
  job_id TEXT,
  step TEXT,
  input TEXT,
  message TEXT,
  at TEXT,
  PRIMARY KEY (run_id, seq)
);
CREATE TABLE tool_use (
  run_id TEXT NOT NULL,
  seq INTEGER NOT NULL,
  job_id TEXT,
  kind TEXT NOT NULL,
  key TEXT NOT NULL,
  count INTEGER NOT NULL,
  PRIMARY KEY (run_id, seq, kind, key)
);
CREATE INDEX tool_use_kind ON tool_use (kind, key);
CREATE TABLE workspace_builds (
  build TEXT PRIMARY KEY,
  layer TEXT NOT NULL,
  source_commit TEXT NOT NULL,
  first_seen_ts REAL NOT NULL,
  last_seen_ts REAL NOT NULL,
  inventory TEXT
);
"""

# Samples cannot be rebuilt from `run.json`, so they live outside TABLES and survive a schema change and a rebuild.
SAMPLE_SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
  ts REAL NOT NULL,
  scope TEXT NOT NULL,
  run_id TEXT,
  method TEXT NOT NULL,
  cpu_pct REAL NOT NULL,
  mem_bytes INTEGER NOT NULL,
  mem_total_bytes INTEGER,
  claude_partial INTEGER,
  PRIMARY KEY (ts, scope)
);
CREATE INDEX IF NOT EXISTS samples_run ON samples (run_id, ts);
CREATE TABLE IF NOT EXISTS rollups (
  hour_ts INTEGER NOT NULL,
  scope TEXT NOT NULL,
  run_id TEXT,
  method TEXT NOT NULL,
  samples INTEGER NOT NULL,
  cpu_avg REAL NOT NULL,
  cpu_max REAL NOT NULL,
  mem_avg REAL NOT NULL,
  mem_max INTEGER NOT NULL,
  PRIMARY KEY (hour_ts, scope)
);
CREATE TABLE IF NOT EXISTS claude_other (
  hour_ts INTEGER PRIMARY KEY,
  tokens INTEGER NOT NULL
);
"""

RUN_TABLES = ("runs", "steps", "workspace_events", "tool_use")
TABLES = (*RUN_TABLES, "workspace_builds")
WINDOWS = {"1h": 3600, "24h": 86_400, "7d": 7 * 86_400, "30d": 30 * 86_400, "90d": 90 * 86_400}
COST_BY = ("run", "step")
GROUPS = (
    "summary",
    "flow",
    "cost",
    "workspace",
    "resources",
    "projects",
    "loops",
    "tools",
    "report",
    "snapshot",
)
# Every gate is a row of its own, whose duration is the wait for a person.
GATES = (
    "approve_investigation",
    "answer_decisions",
    "approve_spec",
    "approve_plan",
    "answer",
    "review_mr",
)
STEP_ORDER = (
    "fetch_ticket",
    "preflight",
    "prepare",
    "investigate",
    "approve_investigation",
    "shape",
    "answer_decisions",
    "approve_spec",
    "plan",
    "answer",
    "approve_plan",
    "implement",
    "open_mr",
    "watch_ci",
    "review_mr",
    "comment",
)
SEND_BACKS = ("reject_plan", "request_changes")
ENDED = ("COMPLETED", "CANCELLED")
# The steps whose job may call a model through the gateway, so their ledger total is looked up.
MODEL_STEPS = ("plan", "investigate", "shape", "implement")
# Every open state not named here waits on a person: the gates, a pause, an exceeded budget and a failed run.
IN_FLIGHT = {"RUNNING": "running", "AWAITING_MR_REVIEW": "in_review", "UNKNOWN": "unknown"}
# The error kinds a failed row is counted under, matched in order on its `last_error`, which holds the workflow's or the
# runner's own message. Free text is never grouped.
ERROR_KINDS = (
    ("cancelled", re.compile(r"^Cancelled$")),
    ("budget", re.compile(r"^Stopped: budget|token allowance is spent")),
    ("rate_limit", re.compile(r"shared inference limit")),
    ("timeout", re.compile(r"timed out|did not finish within|timeout", re.I)),
    ("job_lost", re.compile(r"job \S+ is (lost|cancelled)")),
    ("no_changes", re.compile(r"without changing any file")),
    ("questions", re.compile(r"asked for input")),
    ("git", re.compile(r"\bgit\b", re.I)),
    ("validation", re.compile(r"failed validation|invalid|refused", re.I)),
)
TOOL_KINDS = ("calls", "errors", "refused", "skills", "agents", "scripts")
# Positions in a run row that the build and timestamp reads use.
RUN_TS = 8
RUN_BUILD = 16
RECENT_RUNS = 100
DAY_S = 86_400
SAMPLE_DAYS = 14
LATEST = 10


class InvalidQuery(ValueError):
    """A query value outside its allowed set, answered as a 422 that lists the allowed values."""

    def __init__(self, error: str, allowed: Iterable[str]) -> None:
        super().__init__(error)
        self.error = error
        self.allowed = list(allowed)


def window_s(window: str) -> int:
    if window not in WINDOWS:
        raise InvalidQuery("invalid_window", WINDOWS)
    return WINDOWS[window]


def metric(value, unit: str, better: str, source: str, partial: bool = False, **extra) -> dict:
    """One number as every endpoint answers it: its unit, which way is better, where it came from, and whether part
    of the window had no data for it, so a gap reads as a gap and never as zero."""
    return {
        "value": value,
        "unit": unit,
        "better": better,
        "source": source,
        "partial": partial,
        **extra,
    }


def cost_per_merged_pr(costs: list[float]) -> dict:
    """The mean cost of the runs that merged, given each one's cost. A completed run is a merged one, and with none
    the value is a gap (partial, null), never zero."""
    return metric(
        round(sum(costs) / len(costs), 6) if costs else None,
        "usd",
        "down",
        "run_json",
        partial=not costs,
        merged_prs=len(costs),
    )


def error_kind(step: str, status: str, last_error: str | None) -> str | None:
    if status != "failed":
        return None
    if step == "preflight":
        return "preflight"
    for kind, pattern in ERROR_KINDS:
        if last_error and pattern.search(last_error):
            return kind
    return "other"


def job_id_of(run_id: str, row: dict) -> str | None:
    """The row's job id: the one its detail names, or for a model step the `<run_id>-<step>-<n>` the workflow gives
    every model-backed row, `n` counting the step's rows up to and including this one, which is its iteration."""
    named = (row.get("detail") or {}).get("job_id")
    if named:
        return named
    if row.get("step") in MODEL_STEPS:
        return f"{run_id}-{row['step']}-{row.get('iteration', 1)}"
    return None


def _percentile(values: list[int], share: float) -> int | None:
    """Nearest rank: the smallest value at or above `share` of the values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, UTC).isoformat()


def _ts(value) -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if not isinstance(value, str) or not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return (parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)).timestamp()


def _build_id(workspace: dict | None) -> str | None:
    """A workspace build as `<layer>@<sha12>`, the name two versions of one project's workspace are compared by."""
    if not isinstance(workspace, dict) or not workspace.get("layer") or not workspace.get("commit"):
        return None
    return f"{workspace['layer']}@{str(workspace['commit'])[:12]}"


def _workspace_columns(record: dict) -> tuple:
    """A run's project (its layer, or `none` for a run with no AI workspace), build and target id."""
    workspace = record.get("workspace")
    layer = workspace.get("layer") if isinstance(workspace, dict) else None
    target = record.get("target")
    target_id = target.get("id") if isinstance(target, dict) else target
    return (layer or "none", _build_id(workspace), target_id)


def _cause(kind: str | None, prev: dict | None) -> list[str]:
    """The fixed names that caused a loop, which are counted: the failing checks of a CI fix, the error kind of a stop
    or a restart. Free text (feedback, answers) is kept as written and never named here."""
    if prev is None or kind is None:
        return []
    if kind == "ci_fix":
        checks = (prev.get("detail") or {}).get("checks") or []
        return [str(c["name"]) for c in checks if c.get("state") == "failing" and c.get("name")]
    if kind in ("budget_stop", "restart"):
        return [error_kind(str(prev.get("step")), "failed", prev.get("last_error")) or "other"]
    return []


def _marks(row: tuple) -> str:
    return ", ".join("?" * len(row))


def _order(step: str) -> int:
    return STEP_ORDER.index(step) if step in STEP_ORDER else len(STEP_ORDER)


class MetricsStore:
    """The runs, their step rows and their example refusals, in SQLite on the wrapper's data volume."""

    def __init__(self, path: str = ":memory:", clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        # True when the tables were made just now, so the wrapper fills them from the artifact store.
        self.fresh = self._migrate()

    def _migrate(self) -> bool:
        with self._lock, self._db:
            self._db.executescript(SAMPLE_SCHEMA)
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
            )
            row = self._db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
            if row and row[0] == str(SCHEMA_VERSION):
                return False
            for table in TABLES:
                self._db.execute(f"DROP TABLE IF EXISTS {table}")
            self._db.executescript(SCHEMA)
            self._db.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('schema', ?)",
                (str(SCHEMA_VERSION),),
            )
        return True

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def clear(self) -> None:
        with self._lock, self._db:
            for table in TABLES:
                self._db.execute(f"DELETE FROM {table}")

    # -- writing -----------------------------------------------------------------------------------

    def index(
        self,
        run_id: str,
        record: dict | None,
        events: list[dict],
        ledger: dict[str, dict] | None = None,
        recorded_ts: float | None = None,
    ) -> dict:
        """Replaces what the database holds for one run with its `run.json` and its workspace events.

        `ledger` maps a job id to the gateway's totals for it, for the rows of gateway-routed jobs.
        """
        ledger = ledger or {}
        rows = list((record or {}).get("steps") or [])
        with self._lock, self._db:
            for table in RUN_TABLES:
                self._db.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
            if record is not None:
                run_row = self._run_row(run_id, record, rows, recorded_ts)
                self._db.execute(
                    f"INSERT INTO runs VALUES ({_marks(run_row)})",
                    run_row,
                )
                kinds = classify_rows(rows)
                build = run_row[RUN_BUILD]
                step_rows = [
                    self._step_row(
                        run_id, seq, r, ledger, build, kinds[seq], rows[seq - 1] if seq else None
                    )
                    for seq, r in enumerate(rows)
                ]
                if step_rows:
                    self._db.executemany(
                        f"INSERT INTO steps VALUES ({_marks(step_rows[0])})", step_rows
                    )
                self._index_tool_use(run_id, rows, ledger)
                self._index_build(record.get("workspace"), run_row[RUN_TS])
            self._db.executemany(
                "INSERT INTO workspace_events VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        run_id,
                        seq,
                        str(e.get("rule") or ""),
                        e.get("job_id"),
                        e.get("step"),
                        e.get("input")
                        if isinstance(e.get("input"), str)
                        else json.dumps(e.get("input")),
                        e.get("message"),
                        e.get("at"),
                    )
                    for seq, e in enumerate(events)
                    if e.get("rule")
                ],
            )
        return {"run_id": run_id, "steps": len(rows) if record else 0, "events": len(events)}

    def _run_row(
        self, run_id: str, record: dict, rows: list[dict], recorded_ts: float | None
    ) -> tuple:
        ts = _ts(record.get("recorded_at")) or recorded_ts or self._clock()
        ticket = record.get("ticket") or {}
        actions = [g.get("action") for g in record.get("gate_actions") or []]
        return (
            run_id,
            record.get("ticket_id"),
            ticket.get("key") or record.get("ticket_id"),
            record.get("owner"),
            record.get("pipeline"),
            str(record.get("outcome") or "UNKNOWN"),
            rows[0].get("started_at") if rows else None,
            _iso(ts),
            ts,
            int(record.get("tokens") or 0),
            float(record.get("cost_usd") or 0.0),
            sum(a in SEND_BACKS for a in actions),
            sum(int(n or 0) for n in (record.get("rounds") or {}).values()),
            int(any(int(r.get("attempts") or 0) > 1 for r in rows)),
            # Records from before story 1 carry no step cost, start time or error, so their values are partial.
            int(bool(rows) and all("cost_usd" in r for r in rows)),
            *_workspace_columns(record),
        )

    @staticmethod
    def _step_row(
        run_id: str,
        seq: int,
        row: dict,
        ledger: dict[str, dict],
        run_build: str | None,
        kind: str | None,
        prev: dict | None,
    ) -> tuple:
        detail = row.get("detail") or {}
        lost = detail.get("attempts_usage") or []
        job_id = job_id_of(run_id, row)
        cause = _cause(kind, prev)
        used = ledger.get(job_id or "")
        step, status = str(row.get("step")), str(row.get("status"))
        return (
            run_id,
            seq,
            step,
            int(row.get("iteration") or 1),
            status,
            int(row.get("attempts") or 0),
            row.get("started_at"),
            row.get("duration_ms"),
            int(row.get("tokens") or 0),
            row.get("cost_usd"),
            row.get("last_error"),
            error_kind(step, status, row.get("last_error")),
            job_id,
            detail.get("model"),
            detail.get("input_tokens"),
            detail.get("output_tokens"),
            used["input_tokens"] if used else None,
            used["output_tokens"] if used else None,
            int(bool(used.get("estimated"))) if used else None,
            _build_id(detail.get("workspace") or None) or run_build,
            row.get("agent"),
            kind,
            row.get("feedback"),
            json.dumps(row["answers"]) if row.get("answers") else None,
            json.dumps(cause) if cause else None,
            # Attempts the gateway counted are already in the row's tokens, so only the others add to it.
            sum(int(a.get("tokens") or 0) for a in lost if not a.get("counted")),
            json.dumps([a.get("error") for a in lost]) if lost else None,
        )

    def _index_tool_use(self, run_id: str, rows: list[dict], ledger: dict[str, dict]) -> None:
        found = []
        for seq, row in enumerate(rows):
            used = row.get("tool_use") or (row.get("detail") or {}).get("tool_use") or {}
            for kind in TOOL_KINDS:
                for key, count in (used.get(kind) or {}).items():
                    found.append((run_id, seq, job_id_of(run_id, row), kind, str(key), int(count)))
        self._db.executemany("INSERT INTO tool_use VALUES (?, ?, ?, ?, ?, ?)", found)

    def _index_build(self, workspace: dict | None, ts: float) -> None:
        build = _build_id(workspace)
        if not build:
            return
        self._db.execute(
            "INSERT INTO workspace_builds VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT (build) DO UPDATE SET first_seen_ts = MIN(first_seen_ts, excluded.first_seen_ts),"
            " last_seen_ts = MAX(last_seen_ts, excluded.last_seen_ts), inventory = excluded.inventory",
            (
                build,
                workspace["layer"],
                workspace["commit"],
                ts,
                ts,
                json.dumps(workspace.get("inventory")),
            ),
        )

    def prune(self, retention_days: int, keep_from: float | None = None) -> dict[str, int]:
        """Deletes what is older than `retention_days` and returns the deleted count per table.

        `keep_from` holds the run rows and rollups back from that time on, for a month whose snapshot is not yet written.

        A run's rows go with the run, by its `recorded_ts`. Raw samples keep the smaller of the setting and 14 days
        because they are the largest table. A workspace build stays while a run row names it, and the newest build of
        each project always stays, since its inventory is what unused tools are read against.
        """
        now = self._clock()
        cutoff = now - retention_days * DAY_S
        if keep_from is not None:
            cutoff = min(cutoff, keep_from)
        sample_cutoff = now - min(retention_days, SAMPLE_DAYS) * DAY_S
        hour_cutoff = int(cutoff // 3600 * 3600)
        deleted: dict[str, int] = {}
        with self._lock, self._db:
            old = "(SELECT run_id FROM runs WHERE recorded_ts < ?)"
            for table in ("steps", "workspace_events", "tool_use"):
                deleted[table] = self._db.execute(
                    f"DELETE FROM {table} WHERE run_id IN {old}", (cutoff,)
                ).rowcount
            deleted["runs"] = self._db.execute(
                "DELETE FROM runs WHERE recorded_ts < ?", (cutoff,)
            ).rowcount
            deleted["workspace_builds"] = self._db.execute(
                "DELETE FROM workspace_builds WHERE build NOT IN"
                " (SELECT workspace_build FROM runs WHERE workspace_build IS NOT NULL)"
                " AND last_seen_ts < (SELECT MAX(b.last_seen_ts) FROM workspace_builds b"
                " WHERE b.layer = workspace_builds.layer)"
            ).rowcount
            deleted["samples"] = self._db.execute(
                "DELETE FROM samples WHERE ts < ?", (sample_cutoff,)
            ).rowcount
            deleted["rollups"] = self._db.execute(
                "DELETE FROM rollups WHERE hour_ts < ?", (hour_cutoff,)
            ).rowcount
            deleted["claude_other"] = self._db.execute(
                "DELETE FROM claude_other WHERE hour_ts < ?", (hour_cutoff,)
            ).rowcount
        return deleted

    def slice(self, start: float, end: float) -> "MetricsStore":
        """An in-memory copy holding only the runs recorded in [start, end) and the rollups of those hours, with its clock
        at `end`, so the readers answer for a past period through a window as long as the period."""
        copy = MetricsStore(clock=lambda: end)
        with self._lock:
            self._db.backup(copy._db)
        with copy._lock, copy._db:
            gone = "(SELECT run_id FROM runs WHERE recorded_ts < ? OR recorded_ts >= ?)"
            for table in ("steps", "workspace_events", "tool_use"):
                copy._db.execute(f"DELETE FROM {table} WHERE run_id IN {gone}", (start, end))
            copy._db.execute(
                "DELETE FROM runs WHERE recorded_ts < ? OR recorded_ts >= ?", (start, end)
            )
            for table in ("rollups", "claude_other"):
                copy._db.execute(
                    f"DELETE FROM {table} WHERE hour_ts < ? OR hour_ts >= ?", (start, end)
                )
            copy._db.execute("DELETE FROM samples WHERE ts < ? OR ts >= ?", (start, end))
        return copy

    # -- reading -----------------------------------------------------------------------------------

    def _since(self, window: str, now: float | None) -> float:
        return (now if now is not None else self._clock()) - window_s(window)

    def _runs(self, since: float) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(
                "SELECT * FROM runs WHERE recorded_ts >= ? ORDER BY recorded_ts DESC", (since,)
            ).fetchall()

    def _steps(self, since: float) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(
                "SELECT s.*, r.steps_complete FROM steps s JOIN runs r USING (run_id)"
                " WHERE r.recorded_ts >= ? ORDER BY r.recorded_ts, s.seq",
                (since,),
            ).fetchall()

    def rows(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, params).fetchall()

    def now(self) -> float:
        return self._clock()

    def write(self, statements: Iterable[tuple[str, tuple]]) -> None:
        """Runs the statements in one transaction."""
        with self._lock, self._db:
            for sql, params in statements:
                self._db.execute(sql, params)

    def known(self, run_id: str) -> bool:
        with self._lock:
            return bool(
                self._db.execute("SELECT 1 FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            )

    def flow(
        self, window: str, live: list[tuple[str, str]] | None, now: float | None = None
    ) -> dict:
        """Runs in flight from the live view, and step times, gate waits, loops and first-pass success from the
        records written in the window. `live` is each listed run's id and state, None when they could not be read."""
        runs = self._runs(self._since(window, now))
        steps = self._steps(self._since(window, now))
        ended = [r for r in runs if r["outcome"] in ENDED]
        first_pass = [
            r
            for r in ended
            if r["outcome"] == "COMPLETED" and not r["send_backs"] and not r["retried"]
        ]
        ci_fixes = sum(1 for s in steps if s["step"] == "watch_ci" and s["iteration"] > 1)
        return {
            "window": window,
            "runs": metric(len(runs), "count", "neither", "run_json"),
            "runs_in_flight": _in_flight(live),
            # A retry that succeeded leaves no trace until per-attempt rows exist (story 15), so the share counts
            # only the retries that failed every attempt and is partial.
            "first_pass_success": metric(
                round(len(first_pass) / len(ended), 4) if ended else None,
                "share",
                "up",
                "run_json",
                partial=True,
                ended_runs=len(ended),
            ),
            "send_backs": _loop_totals(sum(r["send_backs"] for r in runs), len(runs)),
            "question_rounds": _loop_totals(sum(r["question_rounds"] for r in runs), len(runs)),
            "ci_fix_attempts": _loop_totals(ci_fixes, len(runs)),
            "step_time": _durations(steps, gates=False),
            "gate_waits": _durations(steps, gates=True),
        }

    def cost(self, window: str, by: str = "run", now: float | None = None) -> dict:
        if by not in COST_BY:
            raise InvalidQuery("invalid_by", COST_BY)
        since = self._since(window, now)
        runs = self._runs(since)
        steps = self._steps(since)
        cost = round(sum(r["cost_usd"] for r in runs), 6)
        answer = {
            "window": window,
            "by": by,
            "runs": metric(len(runs), "count", "neither", "run_json"),
            "tokens": metric(sum(r["tokens"] for r in runs), "tokens", "down", "run_json"),
            "cost_usd": metric(cost, "usd", "down", "run_json"),
            "cost_per_run": metric(
                round(cost / len(runs), 6) if runs else None, "usd", "down", "run_json"
            ),
            "cost_per_merged_pr": cost_per_merged_pr(
                [r["cost_usd"] for r in runs if r["outcome"] == "COMPLETED"]
            ),
        }
        answer["ledger_check"] = _ledger_check(steps)
        if by == "run":
            by_run: dict[str, list[sqlite3.Row]] = {}
            for s in steps:
                by_run.setdefault(s["run_id"], []).append(s)
            answer["per_run"] = [
                {
                    "run_id": r["run_id"],
                    "ticket_key": r["ticket_key"],
                    "outcome": r["outcome"],
                    "recorded_at": r["recorded_at"],
                    "tokens": metric(r["tokens"], "tokens", "down", "run_json"),
                    "cost_usd": metric(round(r["cost_usd"], 6), "usd", "down", "run_json"),
                    "ledger_tokens": metric(
                        _ledger_total(by_run.get(r["run_id"], [])), "tokens", "down", "ledger"
                    ),
                }
                for r in runs[:RECENT_RUNS]
            ]
        else:
            answer["per_step"] = _per_step(steps)
        return answer

    def summary(
        self, window: str, live: list[tuple[str, str]] | None, now: float | None = None
    ) -> dict:
        """The headline numbers of the flow and cost groups, each naming its window."""
        flow = self.flow(window, live, now)
        cost = self.cost(window, "run", now)

        def windowed(value: dict) -> dict:
            return {**value, "window": window}

        return {
            "window": window,
            "flow": {
                "runs_in_flight": windowed(flow["runs_in_flight"]["total"]),
                "first_pass_success": windowed(flow["first_pass_success"]),
                "send_backs_per_run": windowed(flow["send_backs"]["per_run"]),
            },
            "cost": {
                "tokens": windowed(cost["tokens"]),
                "cost_usd": windowed(cost["cost_usd"]),
                "cost_per_run": windowed(cost["cost_per_run"]),
            },
        }

    def run(self, run_id: str) -> dict | None:
        """One indexed run with its steps, or None when the run is not in the database."""
        with self._lock:
            run = self._db.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
            steps = self._db.execute(
                "SELECT * FROM steps WHERE run_id = ? ORDER BY seq", (run_id,)
            ).fetchall()
        if run is None:
            return None
        rows = [
            {
                k: s[k]
                for k in (
                    "step",
                    "iteration",
                    "status",
                    "attempts",
                    "started_at",
                    "duration_ms",
                    "tokens",
                    "cost_usd",
                    "last_error",
                    "job_id",
                    "ledger_input_tokens",
                    "ledger_output_tokens",
                )
            }
            for s in steps
        ]
        return run_answer(
            run_id,
            run["outcome"],
            "run_json",
            rows,
            run["tokens"],
            run["cost_usd"],
            partial=not run["steps_complete"],
            recorded_at=run["recorded_at"],
        )

    def workspace(self, window: str, now: float | None = None) -> dict:
        """Pipeline use, example refusals by rule, preflight failures and failure reasons by step."""
        since = self._since(window, now)
        runs = self._runs(since)
        steps = self._steps(since)
        with self._lock:
            events = self._db.execute(
                "SELECT e.* FROM workspace_events e LEFT JOIN runs r USING (run_id)"
                " WHERE COALESCE(r.recorded_ts, ?) >= ? ORDER BY e.at DESC, e.run_id, e.seq",
                (self._clock(), since),
            ).fetchall()
        partial = any(not r["steps_complete"] for r in runs)
        pipelines: dict[str, int] = {}
        for r in runs:
            name = r["pipeline"] or "built-in"
            pipelines[name] = pipelines.get(name, 0) + 1
        rules: dict[str, list[dict]] = {}
        for e in events:
            rules.setdefault(e["rule"], []).append(
                {k: e[k] for k in ("run_id", "job_id", "step", "input", "message", "at")}
            )
        with self._lock:
            counts = {
                r["key"]: r["n"]
                for r in self._db.execute(
                    "SELECT t.key, SUM(t.count) AS n FROM tool_use t JOIN runs r USING (run_id)"
                    " WHERE t.kind = 'refused' AND r.recorded_ts >= ? GROUP BY t.key",
                    (since,),
                )
            }
            recorded = {
                r[0]
                for r in self._db.execute(
                    "SELECT DISTINCT run_id FROM tool_use WHERE kind = 'calls'"
                )
            }
        # A run with no counted tool call has no `tool_use`, as a run from before story 12 or one that ran no session.
        tool_partial = any(r["run_id"] not in recorded for r in runs)
        preflight = [s for s in steps if s["error_kind"] == "preflight"]
        reasons: dict[tuple[str, str], int] = {}
        for s in steps:
            if s["error_kind"] and s["error_kind"] != "cancelled":
                reasons[(s["step"], s["error_kind"])] = (
                    reasons.get((s["step"], s["error_kind"]), 0) + 1
                )
        return {
            "window": window,
            "pipelines": [
                {"pipeline": name, "runs": metric(n, "count", "neither", "run_json")}
                for name, n in sorted(pipelines.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
            # Refusals are counted once, in each job's `tool_use` map, and the examples are the texts workspace events keep.
            "refusals": [
                {
                    "rule": rule,
                    "count": metric(
                        counts.get(rule, 0), "count", "down", "tool_use", partial=tool_partial
                    ),
                    "examples": rules.get(rule, [])[:LATEST],
                }
                for rule in sorted({*rules, *counts})
            ],
            "preflight_failures": {
                "count": metric(len(preflight), "count", "down", "run_json", partial=partial),
                "latest": [
                    {
                        "run_id": s["run_id"],
                        "started_at": s["started_at"],
                        "last_error": s["last_error"],
                    }
                    for s in reversed(preflight[-LATEST:])
                ],
            },
            "failure_reasons": [
                {
                    "step": step,
                    "kind": kind,
                    "rows": metric(n, "count", "down", "run_json", partial=partial),
                }
                for (step, kind), n in sorted(
                    reasons.items(), key=lambda kv: (_order(kv[0][0]), -kv[1], kv[0][1])
                )
            ],
        }


def run_answer(
    run_id: str,
    outcome: str,
    source: str,
    rows: list[dict],
    tokens: int,
    cost_usd: float,
    *,
    partial: bool = False,
    recorded_at: str | None = None,
) -> dict:
    """One run's metrics, from the index or from its live view: its steps, gate waits, totals and ledger total."""
    ledger_in = [r["ledger_input_tokens"] for r in rows if r.get("ledger_input_tokens") is not None]
    ledger_out = [
        r["ledger_output_tokens"] for r in rows if r.get("ledger_output_tokens") is not None
    ]
    return {
        "run_id": run_id,
        "outcome": outcome,
        "source": source,
        "recorded_at": recorded_at,
        "steps": rows,
        "gate_waits": [
            {"step": r["step"], "iteration": r["iteration"], "duration_ms": r["duration_ms"]}
            for r in rows
            if r["step"] in GATES and r.get("duration_ms") is not None
        ],
        "tokens": metric(tokens, "tokens", "down", source),
        "cost_usd": metric(round(cost_usd, 6), "usd", "down", source, partial=partial),
        "ledger": {
            "input_tokens": metric(sum(ledger_in), "tokens", "down", "ledger"),
            "output_tokens": metric(sum(ledger_out), "tokens", "down", "ledger"),
        }
        if ledger_in or ledger_out
        else None,
        # The API layer fills these from the host sampler's samples, which this module does not read.
        "resource_peak": None,
        "sampler": "offline",
    }


def _in_flight(live: list[tuple[str, str]] | None) -> dict:
    buckets = {"running": 0, "waiting_on_you": 0, "in_review": 0, "unknown": 0}
    for _, state in live or []:
        if state in ENDED:
            continue
        buckets[IN_FLIGHT.get(state, "waiting_on_you")] += 1
    unread = live is None
    answer = {
        name: metric(None if unread else n, "count", "neither", "step_rows", partial=unread)
        for name, n in buckets.items()
    }
    answer["total"] = metric(
        None if unread else sum(buckets.values()), "count", "neither", "step_rows", partial=unread
    )
    return answer


def _loop_totals(total: int, runs: int) -> dict:
    return {
        "total": metric(total, "count", "down", "run_json"),
        "per_run": metric(round(total / runs, 4) if runs else None, "count", "down", "run_json"),
    }


def _durations(steps: list[sqlite3.Row], *, gates: bool) -> list[dict]:
    found: dict[str, list[int]] = {}
    for s in steps:
        if (s["step"] in GATES) == gates and s["duration_ms"] is not None:
            found.setdefault(s["step"], []).append(s["duration_ms"])
    answer = []
    for step in sorted(found, key=_order):
        values = found[step]
        entry = {
            "step": step,
            "rows": len(values),
            "p50_ms": metric(_percentile(values, 0.5), "ms", "down", "run_json"),
            "p90_ms": metric(_percentile(values, 0.9), "ms", "down", "run_json"),
        }
        if gates:
            entry["total_ms"] = metric(sum(values), "ms", "down", "run_json")
        answer.append(entry)
    return answer


def _ledger_total(steps: list[sqlite3.Row]) -> int | None:
    found = [
        (s["ledger_input_tokens"] or 0) + (s["ledger_output_tokens"] or 0)
        for s in steps
        if s["ledger_input_tokens"] is not None
    ]
    return sum(found) if found else None


# A gap between the ledger and the step rows above this share of the ledger's tokens is a warning.
LEDGER_GAP = 0.05


def _ledger_check(steps: list[sqlite3.Row]) -> dict:
    """The gateway's token total beside the step rows' own `input_tokens` plus `output_tokens`, over the rows whose job
    the gateway counted. `run.json` tokens also count cache tokens, which the ledger does not, so they are not used."""
    jobs: dict[str, tuple[int, int, bool]] = {}
    for s in steps:
        if s["ledger_input_tokens"] is None or s["input_tokens"] is None or not s["job_id"]:
            continue
        # A job's attempts share one job id and one ledger total, so a job is compared once.
        jobs[s["job_id"]] = (
            s["ledger_input_tokens"] + s["ledger_output_tokens"],
            s["input_tokens"] + (s["output_tokens"] or 0),
            bool(s["ledger_estimated"]),
        )
    ledger = sum(j[0] for j in jobs.values())
    rows = sum(j[1] for j in jobs.values())
    gap = abs(ledger - rows) / ledger if ledger else (0.0 if not rows else 1.0)
    return {
        "jobs": metric(len(jobs), "count", "neither", "ledger"),
        "ledger_tokens": metric(ledger, "tokens", "neither", "ledger"),
        "step_tokens": metric(rows, "tokens", "neither", "step_rows"),
        "gap": metric(round(gap, 4), "share", "down", "ledger", partial=not jobs),
        "warning": gap > LEDGER_GAP,
        "estimated": any(j[2] for j in jobs.values()),
    }


def _per_step(steps: list[sqlite3.Row]) -> list[dict]:
    grouped: dict[str, list[sqlite3.Row]] = {}
    for s in steps:
        grouped.setdefault(s["step"], []).append(s)
    answer = []
    for step in sorted(grouped, key=_order):
        rows = grouped[step]
        ledger = [s for s in rows if s["ledger_input_tokens"] is not None]
        answer.append(
            {
                "step": step,
                "rows": len(rows),
                "tokens": metric(sum(s["tokens"] for s in rows), "tokens", "down", "run_json"),
                "cost_usd": metric(
                    round(sum(s["cost_usd"] or 0.0 for s in rows), 6),
                    "usd",
                    "down",
                    "run_json",
                    partial=any(not s["steps_complete"] for s in rows),
                ),
                "ledger_input_tokens": metric(
                    sum(s["ledger_input_tokens"] for s in ledger) if ledger else None,
                    "tokens",
                    "down",
                    "ledger",
                ),
                "ledger_output_tokens": metric(
                    sum(s["ledger_output_tokens"] for s in ledger) if ledger else None,
                    "tokens",
                    "down",
                    "ledger",
                ),
            }
        )
    return answer


# -- filling the database ------------------------------------------------------------------------


async def _content(runner: JobRunner, run_id: str, name: str) -> tuple[dict | None, float | None]:
    found = await runner.artifact(run_id, name)
    if not found:
        return None, None
    return json.loads(found["content"]), found.get("at")


async def index_run(
    store: MetricsStore, runner: JobRunner, gateway: GatewayCaller | None, run_id: str
) -> dict | None:
    """Reads a run's `run.json` and `workspace-events.json` from the runner and indexes them. The gateway's totals
    are copied onto the rows of the jobs it counted. None when the runner holds neither artifact for the run."""
    record, recorded_ts = await _content(runner, run_id, "run.json")
    if record is not None and "outcome" not in record:
        # Only what the prepare step pinned: the run has not written its record yet.
        record = None
    events_body, _ = await _content(runner, run_id, "workspace-events.json")
    events = list((events_body or {}).get("events") or [])
    if record is None and not events:
        return None
    ledger: dict[str, dict] = {}
    if gateway is not None and record is not None:
        jobs = {
            job_id_of(run_id, r) for r in record.get("steps") or [] if r.get("step") in MODEL_STEPS
        }
        for job_id in sorted(j for j in jobs if j):
            try:
                used = await gateway.usage(run_id, job_id)
            except IntegrationError as err:
                log.warning("no ledger total for %s: %s", job_id, err)
                continue
            if used.get("requests"):
                ledger[job_id] = used
    return store.index(run_id, record, events, ledger, recorded_ts)


async def rebuild(store: MetricsStore, runner: JobRunner, gateway: GatewayCaller | None) -> int:
    """Indexes every run the artifact store holds, and only those. Returns how many runs were indexed."""
    run_ids = await runner.runs()
    # Cleared only once the list is read, so an unreachable runner leaves the index as it was.
    store.clear()
    count = 0
    for run_id in run_ids:
        try:
            if await index_run(store, runner, gateway, run_id):
                count += 1
        except (IntegrationError, ValueError) as err:
            log.warning("could not index %s: %s", run_id, err)
    return count


async def _rebuild_from_env() -> int:
    from n8n_integration.gateway import GatewayClient
    from n8n_integration.runner import RunnerClient
    from ticket_agent.config import Settings

    settings = Settings.from_env()
    store = MetricsStore(settings.metrics_db_path or ":memory:")
    gateway = (
        GatewayClient(settings.inference_url, settings.integration_key)
        if settings.integration_key
        else None
    )
    try:
        return await rebuild(store, RunnerClient(settings.runner_url), gateway)
    finally:
        store.close()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m ticket_agent.metrics")
    parser.add_argument("command", choices=["rebuild"], help="rebuild: index every run.json again")
    parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO)
    print(f"indexed {asyncio.run(_rebuild_from_env())} runs")


if __name__ == "__main__":
    main()
