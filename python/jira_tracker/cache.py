"""A read-through cache for what acli printed, so a person can look at the board without every look asking JIRA.

An entry is the raw output of one allowed read command. A fresh entry is served without a call. When JIRA cannot be
reached, a stale entry is served instead of an error, because the page then shows what was true a moment ago and the
person decides. In replay mode nothing is ever asked of JIRA, which is how a snapshot is shown without a login.
"""

import json
import os
import tempfile
import time
from pathlib import Path


class ReadCache:
    def __init__(self, ttl_s: float = 0.0, path: Path | None = None, replay: bool = False) -> None:
        self.ttl_s = ttl_s
        self.replay = replay
        self._path = path
        self._entries: dict[str, dict] = {}
        if path is not None and path.is_file():
            try:
                self._entries = json.loads(path.read_text())
            except ValueError:
                self._entries = {}

    @staticmethod
    def key(argv: tuple[str, ...]) -> str:
        return "\x1f".join(argv)

    def fresh(self, argv: tuple[str, ...]) -> str | None:
        entry = self._entries.get(self.key(argv))
        if entry is None:
            return None
        if self.replay or time.time() - entry["at"] < self.ttl_s:
            return entry["out"]
        return None

    def stale(self, argv: tuple[str, ...]) -> str | None:
        entry = self._entries.get(self.key(argv))
        return entry["out"] if entry else None

    def put(self, argv: tuple[str, ...], out: str) -> None:
        if self.replay or self.ttl_s <= 0:
            return
        self._entries[self.key(argv)] = {"at": time.time(), "out": out}
        if self._path is not None:
            self._save()

    def _save(self) -> None:
        assert self._path is not None
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self._path.parent, suffix=".tmp")
        with os.fdopen(fd, "w") as f:
            json.dump(self._entries, f)
        os.replace(tmp, self._path)
