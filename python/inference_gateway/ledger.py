import re
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass

_STEP = re.compile(r"-([a-z][a-z_]*)-\d+$")

SCHEMA = """
CREATE TABLE IF NOT EXISTS calls (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts REAL NOT NULL,
  run_id TEXT NOT NULL,
  job_id TEXT NOT NULL,
  step TEXT NOT NULL,
  model TEXT NOT NULL,
  input_tokens INTEGER NOT NULL,
  output_tokens INTEGER NOT NULL,
  status INTEGER NOT NULL,
  estimated INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS calls_ts ON calls (ts);
CREATE INDEX IF NOT EXISTS calls_job ON calls (job_id);
CREATE TABLE IF NOT EXISTS allowances (
  job_id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  tokens INTEGER NOT NULL,
  created REAL NOT NULL
);
"""


def step_of(job_id: str) -> str:
    """The step name, read off a job id of the form `<run_id>-<step>-<n>`."""
    match = _STEP.search(job_id)
    return match.group(1) if match else ""


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    requests: int = 0
    estimated: bool = False

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class Ledger:
    """One row per model call and one allowance per job, in SQLite on a volume.

    The token window is not stored: it is the rows of the last minute, so a restart rebuilds it by reading them.
    """

    def __init__(self, path: str, clock: Callable[[], float]) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._db.commit()

    def record(
        self,
        run_id: str,
        job_id: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        status: int,
        estimated: bool,
    ) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO calls (ts, run_id, job_id, step, model, input_tokens, output_tokens, status, estimated)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    self._clock(),
                    run_id,
                    job_id,
                    step_of(job_id),
                    model,
                    input_tokens,
                    output_tokens,
                    status,
                    int(estimated),
                ),
            )
            self._db.commit()

    def rows_since(self, since: float) -> list[tuple[float, int]]:
        """`(ts, tokens)` of the calls finished after `since`, oldest first."""
        with self._lock:
            cur = self._db.execute(
                "SELECT ts, input_tokens + output_tokens FROM calls WHERE ts > ? AND input_tokens + output_tokens > 0 ORDER BY ts, id",
                (since,),
            )
            return cur.fetchall()

    def calls_page(self, since: float, after: int, limit: int) -> list[dict]:
        """Calls finished at or after `since` with an id above `after`, oldest first, at most `limit`.

        The id is the cursor: a call written during paging gets a later id, so no page skips or repeats a row.
        """
        with self._lock:
            cur = self._db.execute(
                "SELECT id, ts, run_id, job_id, step, model, input_tokens, output_tokens, status, estimated"
                " FROM calls WHERE ts >= ? AND id > ? ORDER BY id LIMIT ?",
                (since, after, limit),
            )
            names = [c[0] for c in cur.description]
            rows = [dict(zip(names, r, strict=True)) for r in cur.fetchall()]
        for row in rows:
            row["estimated"] = bool(row["estimated"])
        return rows

    def delete_before(self, cutoff: float) -> int:
        """Deletes the calls finished before `cutoff` and returns how many. Allowances are not calls and stay."""
        with self._lock:
            cur = self._db.execute("DELETE FROM calls WHERE ts < ?", (cutoff,))
            self._db.commit()
            return cur.rowcount

    def set_allowance(self, run_id: str, job_id: str, tokens: int) -> int:
        """Records the allowance of a job once. A second call changes nothing and returns what is stored."""
        with self._lock:
            self._db.execute(
                "INSERT OR IGNORE INTO allowances (job_id, run_id, tokens, created) VALUES (?, ?, ?, ?)",
                (job_id, run_id, tokens, self._clock()),
            )
            self._db.commit()
            return self._db.execute(
                "SELECT tokens FROM allowances WHERE job_id = ?", (job_id,)
            ).fetchone()[0]

    def allowance(self, run_id: str, job_id: str) -> int | None:
        with self._lock:
            row = self._db.execute(
                "SELECT tokens FROM allowances WHERE job_id = ? AND run_id = ?", (job_id, run_id)
            ).fetchone()
        return row[0] if row else None

    def usage(self, run_id: str, job_id: str | None = None) -> Usage:
        # Every row counts, a refused one has no tokens and a call that was cut short has the tokens it used.
        query = "SELECT COALESCE(SUM(input_tokens), 0), COALESCE(SUM(output_tokens), 0),"
        query += " COALESCE(SUM(input_tokens + output_tokens > 0), 0), COALESCE(MAX(estimated AND input_tokens + output_tokens > 0), 0)"
        query += " FROM calls WHERE run_id = ?"
        args: tuple = (run_id,)
        if job_id is not None:
            query += " AND job_id = ?"
            args = (run_id, job_id)
        with self._lock:
            input_tokens, output_tokens, requests, estimated = self._db.execute(
                query, args
            ).fetchone()
        return Usage(input_tokens, output_tokens, requests, bool(estimated))

    def close(self) -> None:
        with self._lock:
            self._db.close()
