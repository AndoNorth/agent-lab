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
);
CREATE TABLE IF NOT EXISTS gh_items (
    number INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open', labels TEXT NOT NULL DEFAULT '[]', head TEXT, base TEXT,
    merged INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
    author TEXT NOT NULL DEFAULT 'mock-user', author_association TEXT NOT NULL DEFAULT 'OWNER'
);
CREATE TABLE IF NOT EXISTS gh_comments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, number INTEGER NOT NULL, body TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gh_labels (name TEXT PRIMARY KEY, color TEXT NOT NULL, description TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS gl_mrs (
    iid INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, description TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'opened', source_branch TEXT NOT NULL, target_branch TEXT NOT NULL,
    pipeline TEXT, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS gl_notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT, iid INTEGER NOT NULL, body TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
)
"""
_TABLES = ("tickets", "gh_items", "gh_comments", "gh_labels", "gl_mrs", "gl_notes")


class Database:
    """SQLite store for the mock services. One short-lived connection per call keeps it thread safe."""

    def __init__(self, path: str) -> None:
        self._path = path

    @contextmanager
    def conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self._path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def init(self) -> None:
        # Imported here because the GitHub seed needs the timestamp helper that lives beside the router.
        from mock_apis.github import seed_github

        with self.conn() as conn:
            conn.executescript(_SCHEMA)
            # A database file kept from before issues had an author keeps its issues, which the repo's owner wrote.
            have = {r[1] for r in conn.execute("PRAGMA table_info(gh_items)")}
            for column in ("author", "author_association"):
                if column not in have:
                    default = "mock-user" if column == "author" else "OWNER"
                    conn.execute(
                        f"ALTER TABLE gh_items ADD COLUMN {column} TEXT NOT NULL DEFAULT '{default}'"
                    )
            if conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0] == 0:
                conn.executemany(
                    "INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            t["key"],
                            t["project"],
                            t["summary"],
                            t["type"],
                            t["priority"],
                            json.dumps(t["labels"]),
                            t["description"],
                            json.dumps(t["acceptance"]),
                            t["sim"],
                        )
                        for t in SEED_TICKETS
                    ],
                )
            if conn.execute("SELECT COUNT(*) FROM gh_items").fetchone()[0] == 0:
                seed_github(conn)

    def reset(self) -> None:
        with self.conn() as conn:
            for table in _TABLES:
                conn.execute(f"DROP TABLE IF EXISTS {table}")
        self.init()

    def count(self) -> int:
        with self.conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]

    def count_issues(self) -> int:
        with self.conn() as conn:
            return conn.execute("SELECT COUNT(*) FROM gh_items WHERE kind = 'issue'").fetchone()[0]

    def get_ticket(self, key: str) -> dict | None:
        with self.conn() as conn:
            row = conn.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
        return self._to_dict(row) if row else None

    def list_tickets(self, projects: list[str] | None) -> list[dict]:
        with self.conn() as conn:
            rows = conn.execute("SELECT * FROM tickets ORDER BY key").fetchall()
        tickets = [self._to_dict(row) for row in rows]
        if projects is None:
            return tickets
        return [t for t in tickets if t["project"] in projects]

    def delete_for_test(self, key: str) -> None:
        with self.conn() as conn:
            conn.execute("DELETE FROM tickets WHERE key = ?", (key,))

    @staticmethod
    def _to_dict(row: sqlite3.Row) -> dict:
        ticket = dict(row)
        ticket["labels"] = json.loads(ticket["labels"])
        ticket["acceptance"] = json.loads(ticket["acceptance"])
        return ticket
