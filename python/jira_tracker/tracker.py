import json
import re
import time
from datetime import UTC, datetime
from typing import Any

from jira_tracker.acli import KEY, AcliError, AcliRunner
from jira_tracker.cache import ReadCache
from jira_tracker.mapping import BASE_FIELDS, issues_of, to_ticket
from jira_tracker.scope import Scope
from local_backend.util import PortError

_ORDER_BY = re.compile(r"\border\s+by\b.*$", re.IGNORECASE | re.DOTALL)
READ_ONLY_MESSAGE = (
    "the JIRA tracker is read-only: the agent does not write to JIRA, a person moves the ticket"
)
# A failure of JIRA itself, as opposed to a refusal: the last answer is better than none.
_SERVE_STALE = {"unavailable", "timeout", "rate_limit"}


def read_only_result(wanted: str | None = None) -> dict:
    """The answer of a write on a read-only tracker: not a failure, so the caller records a skip and does not retry.
    `wanted` is the JIRA status a person should move the ticket to, when the neutral status maps to one."""
    result = {"read_only": True, "applied": False, "message": READ_ONLY_MESSAGE}
    if wanted:
        result["wanted"] = wanted
    return result


def _quoted(values: list[str] | tuple[str, ...]) -> str:
    return ", ".join('"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values)


def scoped_jql(
    base: str,
    labels: tuple[str, ...] | str,
    *,
    clauses: tuple[str, ...] = (),
    statuses: tuple[str, ...] = (),
) -> str:
    """The configured scope, always combined with the opt-in label. A trailing ORDER BY of the base stays last."""
    labels = (labels,) if isinstance(labels, str) else labels
    order = _ORDER_BY.search(base)
    parts = [f"({_ORDER_BY.sub('', base).strip()})"]
    if len(labels) == 1:
        parts.append(f"labels = {_quoted(labels)}")
    elif labels:
        parts.append(f"labels in ({_quoted(labels)})")
    parts += [f"({c})" for c in clauses]
    if statuses:
        parts.append(f"status in ({_quoted(statuses)})")
    return f"{' AND '.join(parts)} {order.group(0) if order else 'ORDER BY key ASC'}"


class JiraTracker:
    """The tracker port over JIRA, through acli, for reading only.

    Only tickets that carry an opt-in label are in play: a listing holds no other, and a read of another one answers
    as if it did not exist. `tracker-comment` and `tracker-set-status` call nothing and answer the read-only result.
    """

    def __init__(
        self, acli: AcliRunner | None, scope: Scope, cache: ReadCache | None = None
    ) -> None:
        scope.validate()
        self._acli = acli
        self._scope = scope
        self._cache = cache or ReadCache(scope.cache_ttl_s, scope.cache_file, scope.replay)
        self._labels = set(scope.labels)
        # When the last read was made, whether the cache served it, and whether it did so because the tracker failed.
        self._last_read: tuple[float, bool, bool] = (time.time(), False, False)
        extra = [f for f in (scope.team_field, scope.acceptance_field) if f]
        self._fields = ",".join((*BASE_FIELDS, *extra))
        # `acli workitem search` rejects `project` and custom fields (view accepts both), so a listing asks for the
        # plain fields only and takes the project from the key and the team from the group that matched.
        self._search_fields = ",".join(f for f in BASE_FIELDS if f != "project")
        self._by_neutral: dict[str, list[str]] = {}
        for jira_status, neutral in scope.status_map.items():
            self._by_neutral.setdefault(neutral, []).append(jira_status)

    def _read(self, *argv: str, refresh: bool = False) -> Any:
        try:
            return json.loads(self._run(argv, refresh))
        except AcliError as err:
            raise _port_error(err) from err
        except ValueError as err:
            raise PortError(502, "acli answered with output that is not JSON") from err

    def _run(self, argv: tuple[str, ...], refresh: bool = False) -> str:
        cache = self._cache
        if (hit := cache.fresh(argv, refresh=refresh)) is not None:
            self._last_read = (cache.at(argv) or time.time(), True, False)
            return hit
        if cache.replay or self._acli is None:
            raise AcliError("not_found", "not in the cached snapshot")
        try:
            out = self._acli.run(*argv)
        except AcliError as err:
            if err.kind in _SERVE_STALE and (old := cache.stale(argv)) is not None:
                self._last_read = (cache.at(argv) or time.time(), True, True)
                return old
            raise
        cache.put(argv, out)
        self._last_read = (cache.at(argv) or time.time(), False, False)
        return out

    def _ticket(self, item: dict, summary_only: bool) -> dict:
        scope = self._scope
        return to_ticket(
            item,
            site_url=scope.site_url,
            acceptance_field=scope.acceptance_field,
            summary_only=summary_only,
            status_map=scope.status_map,
            team_field=scope.team_field,
        )

    def _in_play(self, ticket: dict) -> bool:
        return not self._labels or bool(self._labels & set(ticket["labels"]))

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
        if not self._in_play(ticket):
            # Out of play: the agent reads no ticket that a person has not opted in.
            raise PortError(
                404, f"no ticket {ticket_id} carries the {' or '.join(sorted(self._labels))} label"
            )
        return ticket

    def views(self) -> dict:
        """The names a caller may choose: only what the scope file defines, never free query text."""
        scope = self._scope
        return {
            "groups": list(scope.groups),
            "sprints": list(scope.sprints),
            "default_group": scope.group,
            "default_sprint": scope.sprint,
        }

    def _choice(self, kind: str, chosen: str | None, known: dict[str, str]) -> None:
        if chosen is not None and chosen not in known:
            raise PortError(
                400, f"invalid input: {kind} {chosen!r} is not offered: {sorted(known)}"
            )

    def list_issues(
        self,
        status: str,
        limit: int,
        group: str | None = None,
        sprint: str | None = None,
        refresh: bool = False,
    ) -> list[dict]:
        scope = self._scope
        self._choice("group", group, scope.groups)
        self._choice("sprint", sprint, scope.sprints)
        group = group or scope.group
        sprint = sprint or scope.sprint
        sprint_clause = scope.sprints[sprint] if sprint else ""
        names = [group] if group else list(scope.groups)
        limit = max(limit, scope.list_limit)
        # Dispatch only from the dispatch statuses: Done, Rejected and the rest never list as ready.
        statuses = (
            scope.dispatch_statuses
            if status == "ready"
            else tuple(self._by_neutral.get(status, ()))
        )
        if not statuses:
            return []
        # One search per team group, because a listing cannot return the team field: the group that matched names it.
        runs = [(g, scope.groups[g]) for g in names] or [(None, "")]
        tickets: list[dict] = []
        seen: set[str] = set()
        oldest, cached, stale = float("inf"), False, False
        for name, fragment in runs:
            clauses = tuple(c for c in (fragment, sprint_clause) if c)
            jql = scoped_jql(scope.base_jql, scope.labels, clauses=clauses, statuses=statuses)
            payload = self._read(
                "jira", "workitem", "search", "--jql", jql, "--json",
                "--limit", str(limit), "--fields", f"key,{self._search_fields}",
                refresh=refresh,
            )  # fmt: skip
            at, was_cached, was_stale = self._last_read
            oldest, cached, stale = min(oldest, at), cached or was_cached, stale or was_stale
            for item in issues_of(payload):
                if "key" not in item or item["key"] in seen:
                    continue
                seen.add(item["key"])
                ticket = self._ticket(item, summary_only=True)
                if name and "team" not in ticket:
                    ticket["team"] = name
                tickets.append(ticket)
        stamp = {
            "read_at": datetime.fromtimestamp(min(oldest, time.time()), UTC).isoformat(),
            "cached": cached,
            # True when the tracker could not be reached and the last answer is shown instead.
            "stale": stale,
        }
        # The label is in the query, and checked again here, so a query that is ever loosened still lists nothing else.
        return [{**t, **stamp} for t in tickets if self._in_play(t)][:limit]

    def evict(self, ticket_id: str | None = None) -> dict:
        """Forget cached reads, so the next look asks the tracker. Nothing is written to JIRA."""
        if ticket_id is not None and not KEY.fullmatch(ticket_id):
            raise PortError(400, f"invalid input: {ticket_id!r} is not a JIRA key")
        return {"evicted": self._cache.evict(ticket_id)}

    def comment(self, ticket_id: str, body: str, marker: str | None) -> dict:
        return read_only_result()

    def set_status(self, ticket_id: str, status: str) -> dict:
        names = self._by_neutral.get(status)
        return read_only_result(names[0] if names else None)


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
