"""The GitHub REST endpoints the GitHub backend calls, with GitHub's field names.

Only what the n8n workflows use is served: issues, labels, issue comments, pull requests, the git tree,
file contents and the readme. State is in SQLite beside the mock JIRA tickets. Pull requests are
records with a head branch, and nothing here reads the git remote the runner pushes to.
"""

import base64
import hashlib
import json
import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from mock_apis.chaos import inject
from mock_apis.seed import SEED_TICKETS, SEEDS_ROOT

WEB_BASE = "http://mock-github.test"
LABEL_COLOR = "ededed"
SANDBOX_ROOT = Path(os.environ.get("SFCT_SANDBOX_DIR") or SEEDS_ROOT / "sandbox-package")


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def issue_body(ticket: dict) -> str:
    body = ticket["description"]
    if ticket["acceptance"]:
        body += "\n\n## Acceptance criteria\n" + "\n".join(
            f"- {item}" for item in ticket["acceptance"]
        )
    return body


def issue_labels(ticket: dict) -> list[str]:
    return [
        "agent:ready",
        f"project:{ticket['project']}",
        f"type:{ticket['type']}",
        f"priority:{ticket['priority']}",
        f"sim:{ticket['sim']}",
        *ticket["labels"],
    ]


def seed_github(conn: sqlite3.Connection) -> None:
    """Issues 1 to 16 in seed order. The old ticket keys stay in the titles so demos read as before."""
    now = _now()
    for ticket in SEED_TICKETS:
        labels = issue_labels(ticket)
        conn.execute(
            "INSERT INTO gh_items (kind, title, body, labels, created_at, updated_at) VALUES ('issue', ?, ?, ?, ?, ?)",
            (
                f"{ticket['key']}: {ticket['summary']}",
                issue_body(ticket),
                json.dumps(labels),
                now,
                now,
            ),
        )
        for name in labels:
            conn.execute("INSERT OR IGNORE INTO gh_labels VALUES (?, ?, '')", (name, LABEL_COLOR))


def _require_headers(request: Request) -> None:
    """The workflows must authenticate and pin the API version, as they do against the real service."""
    if (
        not request.headers.get("authorization", "").startswith("Bearer ")
        or len(request.headers["authorization"]) < 10
    ):
        raise HTTPException(status_code=401, detail="Requires authentication")
    if not request.headers.get("x-github-api-version"):
        raise HTTPException(status_code=400, detail="X-GitHub-Api-Version header is required")


router = APIRouter(prefix="/github/repos/{owner}/{repo}", dependencies=[Depends(_require_headers)])
admin_router = APIRouter(prefix="/_admin/github")

CHECK_STATUSES = ("queued", "in_progress", "completed")
CHECK_CONCLUSIONS = (
    None,
    "success",
    "failure",
    "neutral",
    "cancelled",
    "skipped",
    "timed_out",
    "action_required",
    "startup_failure",
)


def not_found() -> JSONResponse:
    return JSONResponse(status_code=404, content={"message": "Not Found"})


def _labels(raw: str) -> list[dict]:
    return [{"name": name, "color": LABEL_COLOR} for name in json.loads(raw)]


def _item_url(owner: str, repo: str, row: sqlite3.Row) -> str:
    return (
        f"{WEB_BASE}/{owner}/{repo}/{'pull' if row['kind'] == 'pull' else 'issues'}/{row['number']}"
    )


def issue_json(owner: str, repo: str, row: sqlite3.Row) -> dict:
    out = {
        "number": row["number"],
        "title": row["title"],
        "body": row["body"],
        "state": row["state"],
        "labels": _labels(row["labels"]),
        "html_url": _item_url(owner, repo, row),
        "user": {"login": row["author"]},
        "author_association": row["author_association"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    if row["kind"] == "pull":
        out["pull_request"] = {"url": f"{WEB_BASE}/api/{owner}/{repo}/pulls/{row['number']}"}
    return out


def pull_json(owner: str, repo: str, row: sqlite3.Row) -> dict:
    return {
        "number": row["number"],
        "title": row["title"],
        "body": row["body"],
        "state": row["state"],
        "merged": bool(row["merged"]),
        "draft": False,
        "html_url": _item_url(owner, repo, row),
        "head": {
            "ref": row["head"],
            "sha": _head_sha(row["head"]),
            "label": f"{owner}:{row['head']}",
        },
        "base": {"ref": row["base"]},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def _item(request: Request, number: int) -> sqlite3.Row | None:
    with request.app.state.db.conn() as conn:
        return conn.execute("SELECT * FROM gh_items WHERE number = ?", (number,)).fetchone()


_RUN_BRANCH = re.compile(r"^agent/(\d+)-")


def _flaky_mr_fails(request: Request, head: str) -> bool:
    """The `sim:flaky-mr` scenario: the first pull request call for each branch of that ticket answers 500.

    The run's branch is `agent/<issue number>-<run suffix>`, so a retry of the same call finds its branch
    already failed once and goes through.
    """
    match = _RUN_BRANCH.match(head)
    if match is None:
        return False
    issue = _item(request, int(match.group(1)))
    if issue is None or "sim:flaky-mr" not in json.loads(issue["labels"] or "[]"):
        return False
    failed: set[str] | None = getattr(request.app.state, "flaky_mr_failed", None)
    if failed is None:
        failed = request.app.state.flaky_mr_failed = set()
    if head in failed:
        return False
    failed.add(head)
    return True


def _target_of(request: Request, number: int) -> str:
    """Comments and labels on a pull request count as the code host, on an issue as the tracker."""
    row = _item(request, number)
    return "codehost" if row is not None and row["kind"] == "pull" else "tracker"


def _page(rows: list, per_page: int, page: int) -> list:
    start = (max(page, 1) - 1) * per_page
    return rows[start : start + per_page]


@router.get("")
async def get_repo(owner: str, repo: str, request: Request):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    return {
        "full_name": f"{owner}/{repo}",
        "default_branch": "main",
        "private": True,
        "has_issues": True,
    }


@router.get("/issues")
async def list_issues(
    owner: str,
    repo: str,
    request: Request,
    labels: str = "",
    state: str = "open",
    since: str = "",
    per_page: int = 30,
    page: int = 1,
):
    if (failed := await inject(request, "tracker")) is not None:
        return failed
    with request.app.state.db.conn() as conn:
        rows = conn.execute("SELECT * FROM gh_items ORDER BY number").fetchall()
    wanted = [name for name in labels.split(",") if name]
    found = []
    for row in rows:
        if state != "all" and row["state"] != state:
            continue
        if since and row["updated_at"] < since:
            continue
        if any(name not in json.loads(row["labels"]) for name in wanted):
            continue
        found.append(issue_json(owner, repo, row))
    return _page(found, per_page, page)


@router.get("/issues/comments/{comment_id}")
async def get_comment(owner: str, repo: str, comment_id: int, request: Request):
    with request.app.state.db.conn() as conn:
        row = conn.execute("SELECT * FROM gh_comments WHERE id = ?", (comment_id,)).fetchone()
    return not_found() if row is None else _comment_json(owner, repo, row)


def _comment_json(owner: str, repo: str, row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "body": row["body"],
        "user": {"login": "mock-user"},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "html_url": f"{WEB_BASE}/{owner}/{repo}/issues/{row['number']}#issuecomment-{row['id']}",
    }


@router.patch("/issues/comments/{comment_id}")
async def update_comment(owner: str, repo: str, comment_id: int, request: Request, body: dict):
    with request.app.state.db.conn() as conn:
        row = conn.execute("SELECT * FROM gh_comments WHERE id = ?", (comment_id,)).fetchone()
    if row is None:
        return not_found()
    if (failed := await inject(request, _target_of(request, row["number"]))) is not None:
        return failed
    with request.app.state.db.conn() as conn:
        conn.execute(
            "UPDATE gh_comments SET body = ?, updated_at = ? WHERE id = ?",
            (body.get("body", ""), _now(), comment_id),
        )
        row = conn.execute("SELECT * FROM gh_comments WHERE id = ?", (comment_id,)).fetchone()
    return _comment_json(owner, repo, row)


@router.delete("/issues/comments/{comment_id}")
async def delete_comment(comment_id: int, request: Request):
    with request.app.state.db.conn() as conn:
        row = conn.execute("SELECT * FROM gh_comments WHERE id = ?", (comment_id,)).fetchone()
    if row is None:
        return not_found()
    if (failed := await inject(request, _target_of(request, row["number"]))) is not None:
        return failed
    with request.app.state.db.conn() as conn:
        conn.execute("DELETE FROM gh_comments WHERE id = ?", (comment_id,))
    return Response(status_code=204)


@router.get("/issues/{number}")
async def get_issue(owner: str, repo: str, number: int, request: Request):
    if (failed := await inject(request, _target_of(request, number))) is not None:
        return failed
    row = _item(request, number)
    return not_found() if row is None else issue_json(owner, repo, row)


@router.patch("/issues/{number}")
async def update_issue(owner: str, repo: str, number: int, request: Request, body: dict):
    if (failed := await inject(request, _target_of(request, number))) is not None:
        return failed
    if _item(request, number) is None:
        return not_found()
    with request.app.state.db.conn() as conn:
        for field in ("title", "body"):
            if field in body:
                conn.execute(
                    f"UPDATE gh_items SET {field} = ?, updated_at = ? WHERE number = ?",
                    (body[field], _now(), number),
                )
    return issue_json(owner, repo, _item(request, number))


@router.get("/issues/{number}/comments")
async def list_comments(
    owner: str,
    repo: str,
    number: int,
    request: Request,
    since: str = "",
    per_page: int = 30,
    page: int = 1,
):
    if (failed := await inject(request, _target_of(request, number))) is not None:
        return failed
    if _item(request, number) is None:
        return not_found()
    with request.app.state.db.conn() as conn:
        rows = conn.execute(
            "SELECT * FROM gh_comments WHERE number = ? ORDER BY id", (number,)
        ).fetchall()
    return _page(
        [_comment_json(owner, repo, r) for r in rows if not since or r["updated_at"] >= since],
        per_page,
        page,
    )


@router.post("/issues/{number}/comments", status_code=201)
async def create_comment(owner: str, repo: str, number: int, request: Request, body: dict):
    if (failed := await inject(request, _target_of(request, number))) is not None:
        return failed
    if _item(request, number) is None:
        return not_found()
    if not isinstance(body.get("body"), str) or not body["body"]:
        return JSONResponse(status_code=422, content={"message": "Validation Failed"})
    now = _now()
    with request.app.state.db.conn() as conn:
        cursor = conn.execute(
            "INSERT INTO gh_comments (number, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (number, body["body"], now, now),
        )
        row = conn.execute("SELECT * FROM gh_comments WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return _comment_json(owner, repo, row)


@router.post("/issues/{number}/labels")
async def add_labels(number: int, request: Request, body: dict):
    if (failed := await inject(request, _target_of(request, number))) is not None:
        return failed
    row = _item(request, number)
    if row is None:
        return not_found()
    labels = json.loads(row["labels"])
    for name in body.get("labels", []):
        if name not in labels:
            labels.append(name)
    with request.app.state.db.conn() as conn:
        conn.execute(
            "UPDATE gh_items SET labels = ?, updated_at = ? WHERE number = ?",
            (json.dumps(labels), _now(), number),
        )
        for name in labels:
            conn.execute("INSERT OR IGNORE INTO gh_labels VALUES (?, ?, '')", (name, LABEL_COLOR))
    return _labels(json.dumps(labels))


@router.delete("/issues/{number}/labels/{name}")
async def remove_label(number: int, name: str, request: Request):
    if (failed := await inject(request, _target_of(request, number))) is not None:
        return failed
    row = _item(request, number)
    if row is None:
        return not_found()
    labels = json.loads(row["labels"])
    if name not in labels:
        return JSONResponse(status_code=404, content={"message": "Label does not exist"})
    labels.remove(name)
    with request.app.state.db.conn() as conn:
        conn.execute(
            "UPDATE gh_items SET labels = ?, updated_at = ? WHERE number = ?",
            (json.dumps(labels), _now(), number),
        )
    return _labels(json.dumps(labels))


@router.get("/labels")
async def list_labels(request: Request, per_page: int = 30, page: int = 1):
    if (failed := await inject(request, "tracker")) is not None:
        return failed
    with request.app.state.db.conn() as conn:
        rows = conn.execute("SELECT name, color FROM gh_labels ORDER BY name").fetchall()
    return _page([{"name": r["name"], "color": r["color"]} for r in rows], per_page, page)


@router.post("/labels", status_code=201)
async def create_label(request: Request, body: dict):
    if (failed := await inject(request, "tracker")) is not None:
        return failed
    name = body.get("name")
    with request.app.state.db.conn() as conn:
        if conn.execute("SELECT 1 FROM gh_labels WHERE name = ?", (name,)).fetchone():
            return JSONResponse(
                status_code=422,
                content={
                    "message": "Validation Failed",
                    "errors": [{"resource": "Label", "code": "already_exists", "field": "name"}],
                },
            )
        conn.execute(
            "INSERT INTO gh_labels VALUES (?, ?, ?)",
            (name, body.get("color", LABEL_COLOR), body.get("description", "")),
        )
    return {"name": name, "color": body.get("color", LABEL_COLOR)}


@router.get("/pulls")
async def list_pulls(
    owner: str,
    repo: str,
    request: Request,
    head: str = "",
    state: str = "open",
    per_page: int = 30,
    page: int = 1,
):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    with request.app.state.db.conn() as conn:
        rows = conn.execute("SELECT * FROM gh_items WHERE kind = 'pull' ORDER BY number").fetchall()
    # GitHub's head filter is `user:branch`.
    branch = head.split(":", 1)[-1] if head else ""
    found = [
        pull_json(owner, repo, r)
        for r in rows
        if (state == "all" or r["state"] == state) and (not branch or r["head"] == branch)
    ]
    return _page(found, per_page, page)


@router.post("/pulls", status_code=201)
async def create_pull(owner: str, repo: str, request: Request, body: dict):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    head, base, title = body.get("head"), body.get("base"), body.get("title")
    if not all(isinstance(v, str) and v for v in (head, base, title)):
        return JSONResponse(status_code=422, content={"message": "Validation Failed"})
    if _flaky_mr_fails(request, head):
        return JSONResponse(status_code=500, content={"message": "Server Error"})
    with request.app.state.db.conn() as conn:
        if conn.execute(
            "SELECT 1 FROM gh_items WHERE kind = 'pull' AND head = ? AND state = 'open'", (head,)
        ).fetchone():
            return JSONResponse(
                status_code=422,
                content={
                    "message": "Validation Failed",
                    "errors": [
                        {
                            "resource": "PullRequest",
                            "code": "custom",
                            "message": f"A pull request already exists for {owner}:{head}.",
                        }
                    ],
                },
            )
        now = _now()
        cursor = conn.execute(
            "INSERT INTO gh_items (kind, title, body, head, base, created_at, updated_at) VALUES ('pull', ?, ?, ?, ?, ?, ?)",
            (title, body.get("body", ""), head, base, now, now),
        )
        row = conn.execute(
            "SELECT * FROM gh_items WHERE number = ?", (cursor.lastrowid,)
        ).fetchone()
    return pull_json(owner, repo, row)


@router.get("/pulls/{number}")
async def get_pull(owner: str, repo: str, number: int, request: Request):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    row = _item(request, number)
    return not_found() if row is None or row["kind"] != "pull" else pull_json(owner, repo, row)


def _head_sha(head: str) -> str:
    return hashlib.sha1(head.encode()).hexdigest()


def _forbidden_by_token() -> JSONResponse:
    return JSONResponse(
        status_code=403,
        content={"message": "Resource not accessible by personal access token"},
    )


def _pull_head(request: Request, ref: str) -> str | None:
    """The head branch of the pull request whose head commit is `ref` (the sha or the branch)."""
    with request.app.state.db.conn() as conn:
        heads = [
            r["head"]
            for r in conn.execute("SELECT head FROM gh_items WHERE kind = 'pull'").fetchall()
        ]
    return next((h for h in heads if ref in (h, _head_sha(h))), None)


@router.get("/commits/{ref}/check-runs")
async def list_check_runs(owner: str, repo: str, ref: str, request: Request):
    """The check runs of a pull request's head commit, as the checks API lists them. `ref` is the head sha."""
    head = _pull_head(request, ref)
    if head is None:
        return not_found()
    if getattr(request.app.state, "gh_checks_forbidden", False):
        return _forbidden_by_token()
    checks = getattr(request.app.state, "gh_checks", {})
    runs = checks.get(head, checks.get("", []))
    # The runs were set newest first, as GitHub lists them, so ids count down along the list.
    ids = [9000 + len(runs) - 1 - i for i in range(len(runs))]
    return {
        "total_count": len(runs),
        "check_runs": [
            {
                "id": run_id,
                "name": run["name"],
                "status": run["status"],
                "conclusion": run["conclusion"],
                "html_url": f"{WEB_BASE}/{owner}/{repo}/runs/{run_id}",
                "output": {"title": run["name"], "summary": run.get("summary")},
            }
            for run_id, run in zip(ids, runs, strict=True)
        ],
    }


def _workflow_run(owner: str, repo: str, run: dict, head_sha: str) -> dict:
    return {
        "id": run["id"],
        "name": run["name"],
        "head_sha": head_sha,
        "status": run["status"],
        "conclusion": run["conclusion"],
        "html_url": f"{WEB_BASE}/{owner}/{repo}/actions/runs/{run['id']}",
    }


@router.get("/actions/runs")
async def list_workflow_runs(owner: str, repo: str, request: Request, head_sha: str = ""):
    """The GitHub Actions workflow runs of a head commit, which a fine-grained token with Actions read may list."""
    if getattr(request.app.state, "gh_actions_forbidden", False):
        return _forbidden_by_token()
    head = _pull_head(request, head_sha) if head_sha else None
    actions = getattr(request.app.state, "gh_actions", {})
    runs = actions.get(head, actions.get("", [])) if head is not None else []
    return {
        "total_count": len(runs),
        "workflow_runs": [_workflow_run(owner, repo, r, head_sha) for r in runs],
    }


@router.get("/actions/runs/{run_id}/jobs")
async def list_workflow_jobs(owner: str, repo: str, run_id: int, request: Request):
    """The jobs of one workflow run. A job's name is the name of the check run GitHub files for it."""
    if getattr(request.app.state, "gh_actions_forbidden", False):
        return _forbidden_by_token()
    actions = getattr(request.app.state, "gh_actions", {})
    run = next((r for runs in actions.values() for r in runs if r["id"] == run_id), None)
    if run is None:
        return not_found()
    return {
        "total_count": len(run["jobs"]),
        "jobs": [
            {
                "id": job["id"],
                "run_id": run_id,
                "name": job["name"],
                "status": job["status"],
                "conclusion": job["conclusion"],
                "html_url": f"{WEB_BASE}/{owner}/{repo}/actions/runs/{run_id}/job/{job['id']}",
                "steps": [
                    {"name": st["name"], "status": "completed", "conclusion": st["conclusion"]}
                    for st in job["steps"]
                ],
            }
            for job in run["jobs"]
        ],
    }


def _valid_actions_run(run: object) -> bool:
    def state_ok(item: object) -> bool:
        return (
            isinstance(item, dict)
            and isinstance(item.get("name"), str)
            and item.get("status") in CHECK_STATUSES
            and item.get("conclusion") in CHECK_CONCLUSIONS
        )

    def job_ok(job: object) -> bool:
        steps = job.get("steps", []) if isinstance(job, dict) else None
        return (
            state_ok(job)
            and isinstance(steps, list)
            and all(
                isinstance(st, dict)
                and isinstance(st.get("name"), str)
                and st.get("conclusion") in CHECK_CONCLUSIONS
                for st in steps
            )
        )

    jobs = run.get("jobs", []) if isinstance(run, dict) else None
    return state_ok(run) and isinstance(jobs, list) and all(job_ok(j) for j in jobs)


@admin_router.post("/actions-runs")
def set_actions_runs(request: Request, body: dict):
    """Mock-only: sets the Actions workflow runs of one pull request's branch, or of every pull request when no branch is given.

    Each run is `{name, status, conclusion, jobs: [{name, status, conclusion, steps?: [{name, conclusion}]}]}`.
    `/_admin/reset` clears them. `{"forbidden": true}` makes both Actions reads answer 403, as a token without
    Actions read gets; `{"forbidden": false}` undoes it.
    """
    if "forbidden" in body:
        request.app.state.gh_actions_forbidden = bool(body["forbidden"])
        return {"forbidden": request.app.state.gh_actions_forbidden}
    runs = body.get("runs", [])
    if not (isinstance(runs, list) and all(_valid_actions_run(r) for r in runs)):
        return JSONResponse(
            {
                "error": "runs are {name, status, conclusion, jobs: [{name, status, conclusion, steps?}]}"
                f" with status in {CHECK_STATUSES} and conclusion in {CHECK_CONCLUSIONS}"
            },
            status_code=400,
        )
    # Ids are unique across branches so a run id names one run when the jobs are read.
    next_id = getattr(request.app.state, "gh_actions_next_id", 7000)
    stored = []
    for r in runs:
        run_id, next_id = next_id, next_id + 1
        jobs = []
        for j in r.get("jobs", []):
            jobs.append({**j, "id": next_id, "steps": j.get("steps", [])})
            next_id += 1
        stored.append({**r, "id": run_id, "jobs": jobs})
    request.app.state.gh_actions_next_id = next_id
    actions = dict(getattr(request.app.state, "gh_actions", {}))
    actions[body.get("branch") or ""] = stored
    request.app.state.gh_actions = actions
    return {"runs": len(runs)}


ASSOCIATIONS = (
    "OWNER",
    "MEMBER",
    "COLLABORATOR",
    "CONTRIBUTOR",
    "FIRST_TIME_CONTRIBUTOR",
    "FIRST_TIMER",
    "MANNEQUIN",
    "NONE",
)


@admin_router.post("/issue")
def create_issue(request: Request, body: dict):
    """Mock-only: opens an issue as a chosen author. GitHub reports who wrote an issue as `author_association`.

    Takes `{title, body?, labels?, login?, author_association?}`; the author defaults to a stranger, since the seeded
    issues are the owner's. `/_admin/reset` removes it.
    """
    title, text = body.get("title"), body.get("body", "")
    labels = body.get("labels", ["agent:ready"])
    association = body.get("author_association", "NONE")
    valid = (
        isinstance(title, str)
        and title
        and isinstance(text, str)
        and isinstance(labels, list)
        and all(isinstance(n, str) for n in labels)
        and association in ASSOCIATIONS
        and isinstance(body.get("login", "stranger"), str)
    )
    if not valid:
        return JSONResponse(
            {
                "error": f"title is a string, labels a list of names, author_association one of {ASSOCIATIONS}"
            },
            status_code=400,
        )
    now = _now()
    with request.app.state.db.conn() as conn:
        cursor = conn.execute(
            "INSERT INTO gh_items (kind, title, body, labels, created_at, updated_at, author, author_association)"
            " VALUES ('issue', ?, ?, ?, ?, ?, ?, ?)",
            (title, text, json.dumps(labels), now, now, body.get("login", "stranger"), association),
        )
        for name in labels:
            conn.execute("INSERT OR IGNORE INTO gh_labels VALUES (?, ?, '')", (name, LABEL_COLOR))
        row = conn.execute(
            "SELECT * FROM gh_items WHERE number = ?", (cursor.lastrowid,)
        ).fetchone()
    return issue_json("mock", "sandbox", row)


@admin_router.delete("/issue/{number}")
def delete_issue(number: int, request: Request):
    """Mock-only: removes an issue made with `POST /issue`, so a check leaves the seed as it found it."""
    with request.app.state.db.conn() as conn:
        conn.execute("DELETE FROM gh_items WHERE number = ? AND kind = 'issue'", (number,))
    return {"deleted": number}


@admin_router.post("/check-runs")
def set_check_runs(request: Request, body: dict):
    """Mock-only: sets the check runs of one pull request's branch, or of every pull request when no branch is given.

    Each run is `{name, status, conclusion, summary?}`, listed newest first as GitHub lists a commit's check runs: the
    first gets the highest id, so of two runs sharing a name the first is the newer. `/_admin/reset` clears them.
    `{"forbidden": true}` makes the read answer 403 as GitHub does for a fine-grained token, which has no Checks
    permission; `{"forbidden": false}` undoes it.
    """
    if "forbidden" in body:
        request.app.state.gh_checks_forbidden = bool(body["forbidden"])
        return {"forbidden": request.app.state.gh_checks_forbidden}
    runs = body.get("runs", [])
    valid = isinstance(runs, list) and all(
        isinstance(r, dict)
        and isinstance(r.get("name"), str)
        and r.get("status") in CHECK_STATUSES
        and r.get("conclusion") in CHECK_CONCLUSIONS
        and isinstance(r.get("summary", ""), str)
        for r in runs
    )
    if not valid:
        return JSONResponse(
            {
                "error": f"runs are {{name, status in {CHECK_STATUSES}, conclusion in {CHECK_CONCLUSIONS}}}"
            },
            status_code=400,
        )
    checks = dict(getattr(request.app.state, "gh_checks", {}))
    checks[body.get("branch") or ""] = [
        {
            "name": r["name"],
            "status": r["status"],
            "conclusion": r.get("conclusion"),
            "summary": r.get("summary"),
        }
        for r in runs
    ]
    request.app.state.gh_checks = checks
    return {"runs": len(runs)}


def _files() -> list[str]:
    if not SANDBOX_ROOT.is_dir():
        return []
    return sorted(
        str(p.relative_to(SANDBOX_ROOT))
        for p in SANDBOX_ROOT.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts
    )


def _file_json(path: str) -> dict:
    data = (SANDBOX_ROOT / path).read_bytes()
    return {
        "type": "file",
        "name": Path(path).name,
        "path": path,
        "size": len(data),
        "encoding": "base64",
        "content": base64.encodebytes(data).decode(),
    }


@router.get("/git/trees/{ref}")
async def get_tree(ref: str, request: Request, recursive: str = ""):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    files = _files()
    if not files:
        return not_found()
    return {
        "sha": hashlib.sha1(ref.encode()).hexdigest(),
        "tree": [{"path": f, "type": "blob"} for f in files],
        "truncated": False,
    }


@router.get("/readme")
async def get_readme(request: Request):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    return _file_json("README.md") if (SANDBOX_ROOT / "README.md").is_file() else not_found()


@router.get("/contents/{path:path}")
async def get_contents(path: str, request: Request, ref: str = ""):
    if (failed := await inject(request, "codehost")) is not None:
        return failed
    target = (SANDBOX_ROOT / path).resolve()
    if not target.is_relative_to(SANDBOX_ROOT.resolve()) or not target.is_file():
        return not_found()
    return _file_json(str(target.relative_to(SANDBOX_ROOT.resolve())))
