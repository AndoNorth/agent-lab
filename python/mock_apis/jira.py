import re

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from mock_apis.seed import LIVE_SIMS

router = APIRouter(prefix="/jira")

# The label a person puts on a ticket to put it in play for the agent. The mock labels the tickets of the live
# seeds, so the others show the opt-in rule: a listing leaves them out.
SANDBOX_LABEL = "aiatm-sandbox"

_PROJECT_CLAUSE = re.compile(
    r"project\s*(?:=|in)\s*\(?([^)]*?)\)*\s*(?:and\b|order\b|$)", re.IGNORECASE
)


def parse_projects(jql: str) -> list[str] | None:
    """Project keys named by a `project = X` or `project in (X, Y)` clause, or None for no filter."""
    match = _PROJECT_CLAUSE.search(jql)
    if not match:
        return None
    return [token.upper() for token in re.findall(r"[A-Za-z][A-Za-z0-9_]*", match.group(1))]


_LABEL_CLAUSE = re.compile(
    r"labels?\s*(?:=|in)\s*\(?\s*([^)]*?)\s*\)?\s*(?:and\b|order\b|$)", re.IGNORECASE
)


def parse_labels(jql: str) -> list[str] | None:
    """Labels named by a `labels = "x"` or `labels in ("x", "y")` clause, or None for no filter."""
    match = _LABEL_CLAUSE.search(jql)
    if not match:
        return None
    return [t.strip("\"'") for t in re.findall(r"\"[^\"]*\"|'[^']*'|[^\s,]+", match.group(1))]


def labels_of(ticket: dict) -> list[str]:
    return [*ticket["labels"], *([SANDBOX_LABEL] if ticket["sim"] in LIVE_SIMS else [])]


# The team field (customfield_10001), the way a Team field answers: an object with an id and a name.
TEAMS = {
    "backend": {"id": "mock-team-backend", "name": "Backend"},
    "infra": {"id": "mock-team-infra", "name": "Infrastructure"},
}
TEAM_OF_PROJECT = {"HOOK": "backend", "BILL": "backend", "AUTH": "infra", "BUG": "infra"}
# The tickets in the active sprint. Every other ticket is in the backlog, with no sprint.
ACTIVE_SPRINT = {"HOOK-101", "HOOK-102", "BILL-203", "AUTH-303", "BUG-401", "BUG-403", "BUG-404"}

# Labelled tickets a person has already moved on in JIRA, so a listing shows that only To Do is offered. They are
# not in the mock database (the seeds are shared with the other trackers), and the mock is not written to.
_MOVED_ON = [
    ("HOOK-901", "Done", "Ship the webhook retry backoff"),
    ("BILL-901", "Rejected", "Support a second currency per invoice"),
    ("AUTH-901", "In Progress", "Rotate the signing keys"),
]
EXTRA_TICKETS = [
    {
        "key": key,
        "project": key.split("-")[0],
        "summary": summary,
        "description": f"{summary}.",
        "type": "Task",
        "priority": "Medium",
        "sim": "small",
        "acceptance": [],
        "labels": [],
        "status": status,
    }
    for key, status, summary in _MOVED_ON
]
_TEAM_CLAUSE = re.compile(r"cf\[10001\]\s*=\s*\"([^\"]+)\"")
_STATUS_CLAUSE = re.compile(
    r"\bstatus\s*(?:=|in)\s*\(?([^)]*?)\)?\s*(?:and\b|order\b|\)|$)", re.IGNORECASE
)


def parse_teams(jql: str) -> list[str] | None:
    found = _TEAM_CLAUSE.findall(jql)
    return found or None


def parse_statuses(jql: str) -> list[str] | None:
    match = _STATUS_CLAUSE.search(jql)
    if not match:
        return None
    return [t.strip("\"'") for t in re.findall(r"\"[^\"]*\"|'[^']*'|[^\s,]+", match.group(1))]


def status_of(ticket: dict) -> str:
    return ticket.get("status", "To Do")


def _adf(text: str) -> dict:
    return {
        "type": "doc",
        "version": 1,
        "content": [{"type": "paragraph", "content": [{"type": "text", "text": text}]}],
    }


def to_issue(ticket: dict) -> dict:
    number = int(ticket["key"].split("-")[1])
    return {
        "id": str(10000 + number),
        "key": ticket["key"],
        "self": f"http://mock-apis:8000/jira/rest/api/3/issue/{ticket['key']}",
        "fields": {
            "summary": ticket["summary"],
            "description": _adf(ticket["description"]),
            "issuetype": {"name": ticket["type"]},
            "priority": {"name": ticket["priority"]},
            "labels": labels_of(ticket),
            "project": {"key": ticket["project"]},
            "status": {"name": status_of(ticket)},
            "customfield_10001": TEAMS[TEAM_OF_PROJECT[ticket["project"]]],
            "customfield_10100": ticket["acceptance"],
        },
    }


def _all_tickets(request: Request, projects: list[str] | None) -> list[dict]:
    tickets = [*request.app.state.db.list_tickets(projects)]
    extras = [t for t in EXTRA_TICKETS if projects is None or t["project"] in projects]
    return sorted([*tickets, *extras], key=lambda t: t["key"])


@router.get("/rest/api/3/issue/{key}")
def get_issue(key: str, request: Request):
    ticket = request.app.state.db.get_ticket(key) or next(
        (t for t in EXTRA_TICKETS if t["key"] == key), None
    )
    if ticket is None:
        return JSONResponse(
            status_code=404,
            content={
                "errorMessages": ["Issue does not exist or you do not have permission to see it."],
                "errors": {},
            },
        )
    return to_issue(ticket)


@router.get("/rest/api/3/search")
def search(request: Request, jql: str = "", maxResults: int = 50):
    tickets = _all_tickets(request, parse_projects(jql))
    wanted = parse_labels(jql)
    if wanted is not None:
        tickets = [t for t in tickets if set(wanted) & set(labels_of(t))]
    if (teams := parse_teams(jql)) is not None:
        tickets = [t for t in tickets if TEAMS[TEAM_OF_PROJECT[t["project"]]]["id"] in teams]
    if (statuses := parse_statuses(jql)) is not None:
        tickets = [t for t in tickets if status_of(t) in statuses]
    if "openSprints()" in jql:
        tickets = [t for t in tickets if t["key"] in ACTIVE_SPRINT]
    elif re.search(r"sprint\s+is\s+empty", jql, re.IGNORECASE):
        tickets = [t for t in tickets if t["key"] not in ACTIVE_SPRINT]
    tickets = tickets[:maxResults]
    return {
        "startAt": 0,
        "maxResults": maxResults,
        "total": len(tickets),
        "issues": [to_issue(t) for t in tickets],
    }
