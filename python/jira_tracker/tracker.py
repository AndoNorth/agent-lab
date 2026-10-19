import json
import re
from typing import Any

from jira_tracker.acli import KEY, AcliError, AcliRunner
from jira_tracker.mapping import BASE_FIELDS, issues_of, to_ticket
from local_backend.util import PortError

LABEL = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_ORDER_BY = re.compile(r"\border\s+by\b.*$", re.IGNORECASE | re.DOTALL)
READ_ONLY_MESSAGE = (
    "the JIRA tracker is read-only: the agent does not write to JIRA, a person moves the ticket"
)


def read_only_result() -> dict:
    """The answer of a write on a read-only tracker: not a failure, so the caller records a skip and does not retry."""
    return {"read_only": True, "applied": False, "message": READ_ONLY_MESSAGE}


def scoped_jql(base_jql: str, label: str) -> str:
    """The configured scope, always combined with the sandbox label. A trailing ORDER BY of the base stays last."""
    order = _ORDER_BY.search(base_jql)
    scope = _ORDER_BY.sub("", base_jql).strip()
    return f'({scope}) AND labels = "{label}" {order.group(0) if order else "ORDER BY key ASC"}'


class JiraTracker:
    """The tracker port over JIRA, through acli, for reading only.

    Only tickets that carry the sandbox label are in play: a listing holds no other, and a read of another one
    answers as if it did not exist. `tracker-comment` and `tracker-set-status` call nothing and answer the
    read-only result.
    """

    def __init__(
        self,
        acli: AcliRunner,
        *,
        base_jql: str,
        label: str = "aiatm-sandbox",
        site_url: str | None = None,
        acceptance_field: str | None = None,
    ) -> None:
        if not base_jql.strip():
            raise ValueError(
                "AIATM_JIRA_BASE_JQL is required: it scopes every read to a team or project"
            )
        if not LABEL.fullmatch(label):
            raise ValueError(f"AIATM_JIRA_SANDBOX_LABEL {label!r} is not a plain label")
        self._acli = acli
        self._jql = scoped_jql(base_jql, label)
        self._label = label
        self._site_url = site_url
        self._fields = ",".join((*BASE_FIELDS, *([acceptance_field] if acceptance_field else [])))
        self._acceptance_field = acceptance_field

    def _read(self, *argv: str) -> Any:
        try:
            return json.loads(self._acli.run(*argv))
        except AcliError as err:
            raise _port_error(err) from err
        except ValueError as err:
            raise PortError(502, "acli answered with output that is not JSON") from err

    def _ticket(self, item: dict, summary_only: bool) -> dict:
        return to_ticket(
            item,
            site_url=self._site_url,
            acceptance_field=self._acceptance_field,
            summary_only=summary_only,
        )

    def get_issue(self, ticket_id: str) -> dict:
        if not KEY.fullmatch(ticket_id):
            # An id that is not a key names no ticket, and never reaches acli.
            raise PortError(404, f"no ticket {ticket_id}: JIRA keys look like STX-123")
        item = self._read("jira", "workitem", "view", ticket_id, "--json", "--fields", self._fields)
        if isinstance(item, list):
            item = item[0] if item else {}
        if not isinstance(item, dict) or "key" not in item:
            raise PortError(502, "acli answered with a work item that has no key")
        ticket = self._ticket(item, summary_only=False)
        if self._label not in ticket["labels"]:
            # Out of play: the agent reads no ticket that a person has not opted in.
            raise PortError(404, f"no ticket {ticket_id} carries the {self._label} label")
        return ticket

    def list_issues(self, status: str, limit: int) -> list[dict]:
        # JIRA holds no agent status, so every ticket in play is ready, and no ticket is in another status.
        if status != "ready":
            return []
        payload = self._read(
            "jira", "workitem", "search", "--jql", self._jql, "--json",
            "--limit", str(limit), "--fields", f"key,{self._fields}",
        )  # fmt: skip
        tickets = [self._ticket(i, summary_only=True) for i in issues_of(payload) if "key" in i]
        # The label is in the query, and checked again here, so a query that is ever loosened still lists nothing else.
        return [t for t in tickets if self._label in t["labels"]][:limit]

    def comment(self, ticket_id: str, body: str, marker: str | None) -> dict:
        return read_only_result()

    def set_status(self, ticket_id: str, status: str) -> dict:
        return read_only_result()


def _port_error(err: AcliError) -> PortError:
    match err.kind:
        case "not_found":
            return PortError(404, "no such ticket, or it is not visible to the acli login")
        case "auth":
            return PortError(401, "acli is not logged in, or the login cannot read this ticket")
        case "rate_limit":
            return PortError(429, "JIRA rate limited the acli login", retry_after_s=30)
        case "timeout":
            return PortError(504, err.message)
        case _:
            return PortError(502, f"acli failed: {err.message}")
