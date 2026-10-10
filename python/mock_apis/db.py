import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from mock_apis.seed import SEED_TICKETS

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    key TEXT PRIMARY KEY, project TEXT NOT NULL, summary TEXT NOT NULL, type TEXT NOT NULL,
    priority TEXT NOT NULL, labels TEXT NOT NULL, description TEXT NOT NULL,
    acceptance TEXT NOT NULL, sim TEXT NOT NULL
)
"""


class Database:
    """SQLite store for the mock services. One short-lived connection per call keeps it thread safe."""

    def __init__(self, path: str) -> None:
        self._path = path

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        with self._conn() as conn:
            conn.execute(_SCHEMA)
            if conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
                conn.executemany(
                    "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (t["key"], t["project"], t["summary"], t["type"], t["priority"],
                         json.dumps(t["labels"]), t["description"], json.dumps(t["acceptance"]), t["sim"])
                        for t in SEED_TICKETS
                    ],
                )

    def reset(self) -> None:
        with self._conn() as conn:
            conn.execute("DROP TABLE IF EXISTS tickets")
        self.init()

    def count(self) -> int:
        with self._conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]

    def get_ticket(self, key: str) -> dict | None:
        with self._conn() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
        return self._to_dict(row) if row else None

    def list_tickets(self, projects: list[str] | None) -> list[dict]:
        with self._conn() as conn:
            rows = conn.execute("SELECT * FROM tickets ORDER BY key").fetchall()
        tickets = [self._to_dict(row) for row in rows]
        if projects is None:
            return tickets
        return [t for t in tickets if t["project"] in projects]

    def delete_for_test(self, key: str) -> None:
        with self._conn() as conn:
            conn.execute("DELETE FROM tickets WHERE key = ?", (key,))

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict:
        ticket = dict(row)
        ticket["labels"] = json.loads(ticket["labels"])
        ticket["acceptance"] = json.loads(ticket["acceptance"])
        return ticket
