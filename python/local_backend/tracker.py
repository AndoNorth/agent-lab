import io
import json
import threading
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from local_backend.util import ID, PortError, atomic_write, upsert_comment

STATUSES = ("ready", "running", "needs-input", "in-review", "done", "failed")
# Present on a Ticket only when the item sets them, so the UI hides what is absent.
OPTIONAL = ("type", "priority", "project")


def _invalid(message: str) -> PortError:
    # Not retryable: the file has to be fixed by a person, and the message says where.
    return PortError(422, f"invalid ticket file: {message}")


class FileTracker:
    """Tickets in a json or yaml file, read on every request so a hand edit shows up on the next one.

    The extension picks the format. A yaml file goes through ruamel's round trip, so the comments of a
    hand-edited file survive a rewrite. A write replaces the file atomically under a lock, and a person
    saving in the same instant can lose one of the two edits: one instance, one person, a PoC.
    """

    def __init__(self, path: Path) -> None:
        self.path = path
        self._yaml = YAML()
        # Dumps the way the sample file is written, so a rewrite does not reshuffle a hand-edited file.
        self._yaml.indent(mapping=2, sequence=4, offset=2)
        self._yaml.preserve_quotes = True
        self._yaml.width = 4096
        self._is_yaml = path.suffix.lower() in (".yaml", ".yml")
        self._lock = threading.Lock()

    def _load(self) -> tuple[Any, list[dict]]:
        try:
            text = self.path.read_text()
            data = self._yaml.load(text) if self._is_yaml else json.loads(text)
        except OSError as err:
            raise _invalid(f"cannot read {self.path.name}: {err.strerror}") from err
        except (ValueError, YAMLError) as err:
            raise _invalid(f"{self.path.name} does not parse: {str(err)[:200]}") from err
        items = data.get("tickets") if hasattr(data, "get") else None
        if not isinstance(items, list):
            raise _invalid(f"{self.path.name} needs a top-level `tickets` list")
        seen: set[str] = set()
        for index, item in enumerate(items, start=1):
            name = f"item {index}"
            if not hasattr(item, "get"):
                raise _invalid(f"{name} is not a mapping")
            ident = item.get("id")
            if not isinstance(ident, str) or not ID.fullmatch(ident):
                raise _invalid(f"{name} has a missing or invalid id (use [A-Za-z0-9._-], up to 64)")
            name = f"item {index} ({ident})"
            if ident in seen:
                raise _invalid(f"{name} repeats an id")
            seen.add(ident)
            if item.get("status") is not None and item["status"] not in STATUSES:
                raise _invalid(
                    f"{name} has the unknown status {item['status']!r}, expected one of {', '.join(STATUSES)}"
                )
            if not isinstance(item.get("title"), str) or not item["title"]:
                raise _invalid(f"{name} has no title")
            for field in ("labels", "acceptance_criteria", "comments"):
                if not isinstance(item.get(field, []), list):
                    raise _invalid(f"{name}: {field} must be a list")
        return data, items

    def _save(self, data: Any) -> None:
        if self._is_yaml:
            out = io.StringIO()
            self._yaml.dump(data, out)
            atomic_write(self.path, out.getvalue())
        else:
            atomic_write(self.path, json.dumps(data, indent=2) + "\n")

    @staticmethod
    def _ticket(item: dict) -> dict:
        ticket = {
            "id": item["id"],
            "key": item.get("key") or item["id"],
            "title": item["title"],
            "body": item.get("body") or "",
            "url": None,
            "status": item.get("status"),
            "labels": [str(v) for v in item.get("labels") or []],
            "acceptance_criteria": [str(v) for v in item.get("acceptance_criteria") or []],
        }
        ticket.update({name: item[name] for name in OPTIONAL if item.get(name)})
        return ticket

    @staticmethod
    def _find(items: list[dict], ticket_id: str) -> dict:
        for item in items:
            if item["id"] == ticket_id:
                return item
        raise PortError(404, f"no ticket {ticket_id}")

    def get_issue(self, ticket_id: str) -> dict:
        return self._ticket(self._find(self._load()[1], ticket_id))

    def views(self) -> dict:
        """Nothing to choose here: a ticket file has one list, so the page shows no selector."""
        return {"groups": [], "sprints": [], "default_group": None, "default_sprint": None}

    def evict(self, ticket_id: str | None = None) -> dict:
        """There is no cache, because the file is read on every request."""
        return {"evicted": 0}

    def list_issues(
        self,
        status: str,
        limit: int,
        group: str | None = None,
        sprint: str | None = None,
        refresh: bool = False,
    ) -> list[dict]:
        for kind, chosen in (("group", group), ("sprint", sprint)):
            if chosen is not None:
                raise PortError(400, f"invalid input: {kind} {chosen!r} is not offered: []")
        read_at = datetime.now(UTC).isoformat()
        found = [self._ticket(item) for item in self._load()[1] if item.get("status") == status]
        return [
            {
                **{k: v for k, v in t.items() if k not in ("body", "acceptance_criteria")},
                "read_at": read_at,
                "cached": False,
                "stale": False,
            }
            for t in found[:limit]
        ]

    def set_status(self, ticket_id: str, status: str) -> dict:
        with self._lock:
            data, items = self._load()
            item = self._find(items, ticket_id)
            # An unchanged status writes nothing, so a retry never rewrites a file a person is editing.
            if item.get("status") != status:
                item["status"] = status
                self._save(data)
        return {"status": status}

    def comment(self, ticket_id: str, body: str, marker: str | None) -> dict:
        with self._lock:
            data, items = self._load()
            item = self._find(items, ticket_id)
            if item.get("comments") is None:
                item["comments"] = []
            comment_id = upsert_comment(item["comments"], body, marker)
            self._save(data)
        return {"comment_id": comment_id}
