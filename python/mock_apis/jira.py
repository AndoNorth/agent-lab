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
            "status": {"name": "To Do"},
            "customfield_10100": ticket["acceptance"],
        },
    }


@router.get("/rest/api/3/issue/{key}")
def get_issue(key: str, request: Request):
    ticket = request.app.state.db.get_ticket(key)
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
    tickets = request.app.state.db.list_tickets(parse_projects(jql))
    wanted = parse_labels(jql)
    if wanted is not None:
        tickets = [t for t in tickets if set(wanted) & set(labels_of(t))]
    tickets = tickets[:maxResults]
    return {
        "startAt": 0,
        "maxResults": maxResults,
        "total": len(tickets),
        "issues": [to_issue(t) for t in tickets],
    }
