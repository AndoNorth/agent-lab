"""The slice of the GitLab REST API that the GitLab backend and scripts/seed-sandbox.sh call, with GitLab's field names.

One project is served (`mock/sandbox`, or AIATM_MOCK_GITLAB_PROJECT). Any other project path answers 404, as an
unreachable project does. Merge requests and notes are records in SQLite beside the GitHub ones, and a merge request
never reads the git remote the runner pushes to. The repository tree and raw files come from the sandbox package, the
same files the GitHub mock serves. When AIATM_MOCK_GITLAB_REPO names a bare git repo (the seed tests), that repo decides
whether the project is empty, and a push to it is what makes it non-empty. Branch protection is a record, and a push to
the bare repo is not refused by it.

`/_admin/gitlab/merge-request` is mock-only: it sets a merge request's pipeline status and state, which a real project
gets from its CI and from a person merging.
"""

import hashlib
import mimetypes
import os
import sqlite3
import subprocess

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from mock_apis.chaos import inject
from mock_apis.github import SANDBOX_ROOT, _flaky_mr_fails, _now, _page
from mock_apis.github import _files as sandbox_files

PROJECT = os.environ.get("AIATM_MOCK_GITLAB_PROJECT", "mock/sandbox")
BRANCH = "main"
WEB_BASE = "http://mock-gitlab.test"
LEVELS = {0: "No one", 30: "Developers + Maintainers", 40: "Maintainers"}
# A merge request's head pipeline holds one of these (GitLab's own words), or null when the project has no CI.
JOB_STATUSES = (
    "created",
    "pending",
    "running",
    "success",
    "failed",
    "canceled",
    "skipped",
    "manual",
)
PIPELINE_STATUSES = (
    "created",
    "waiting_for_resource",
    "preparing",
    "pending",
    "running",
    "success",
    "failed",
    "canceled",
    "skipped",
    "manual",
    "scheduled",
)


def _repo_has_main() -> bool:
    repo = os.environ.get("AIATM_MOCK_GITLAB_REPO")
    if not repo:
        return True
    done = subprocess.run(
        ["git", "--git-dir", repo, "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}"],
        capture_output=True,
    )
    return done.returncode == 0


def _auth(request: Request) -> None:
    if len(request.headers.get("private-token", "")) < 6:
        raise HTTPException(status_code=401, detail="401 Unauthorized")


router = APIRouter(prefix="/gitlab/api/v4", dependencies=[Depends(_auth)])
admin_router = APIRouter(prefix="/_admin/gitlab")


def _not_found(what: str = "Not found") -> JSONResponse:
    return JSONResponse({"message": f"404 {what}"}, status_code=404)


def _only_project(project: str) -> JSONResponse | None:
    return None if project == PROJECT else _not_found("Project Not Found")


async def _inject(request: Request) -> JSONResponse | None:
    """The codehost failure rules. GitLab has no secondary rate limit, so a 403 limit is its 429 with a wait."""
    failed = await inject(request, "codehost")
    if failed is not None and failed.status_code == 403:
        return JSONResponse(
            {"message": "Retry later"}, status_code=429, headers={"retry-after": "2"}
        )
    return failed


def _protection(level_push: int, level_merge: int) -> dict:
    return {
        "name": BRANCH,
        "push_access_levels": [
            {"access_level": level_push, "access_level_description": LEVELS[level_push]}
        ],
        "merge_access_levels": [
            {"access_level": level_merge, "access_level_description": LEVELS[level_merge]}
        ],
        "allow_force_push": False,
    }


def _mr_json(row: sqlite3.Row, *, single: bool) -> dict:
    out = {
        "id": 1000 + row["iid"],
        "iid": row["iid"],
        "project_id": 1,
        "title": row["title"],
        "description": row["description"],
        "state": row["state"],
        "draft": False,
        "source_branch": row["source_branch"],
        "target_branch": row["target_branch"],
        "sha": hashlib.sha1(row["source_branch"].encode()).hexdigest(),
        "web_url": f"{WEB_BASE}/{PROJECT}/-/merge_requests/{row['iid']}",
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "merged_at": row["updated_at"] if row["state"] == "merged" else None,
    }
    # Only the single merge request carries the pipeline, as on gitlab.com.
    if single:
        pipeline = row["pipeline"]
        out["head_pipeline"] = (
            None
            if pipeline is None
            else {
                "id": 5000 + row["iid"],
                "status": pipeline,
                "web_url": f"{WEB_BASE}/{PROJECT}/-/pipelines/{5000 + row['iid']}",
            }
        )
    return out


def _note_json(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "type": None,
        "body": row["body"],
        "author": {"username": "mock-agent"},
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "system": False,
        "noteable_id": 1000 + row["iid"],
        "noteable_type": "MergeRequest",
        "noteable_iid": row["iid"],
    }


def _mr(request: Request, iid: int) -> sqlite3.Row | None:
    with request.app.state.db.conn() as conn:
        return conn.execute("SELECT * FROM gl_mrs WHERE iid = ?", (iid,)).fetchone()


@router.get("/projects/{project:path}/merge_requests/{iid}/notes")
async def list_notes(
    project: str, iid: int, request: Request, per_page: int = 20, page: int = 1, sort: str = "desc"
):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    if _mr(request, iid) is None:
        return _not_found("Merge Request Not Found")
    with request.app.state.db.conn() as conn:
        rows = conn.execute(
            f"SELECT * FROM gl_notes WHERE iid = ? ORDER BY id {'ASC' if sort == 'asc' else 'DESC'}",
            (iid,),
        ).fetchall()
    return _page([_note_json(r) for r in rows], per_page, page)


@router.post("/projects/{project:path}/merge_requests/{iid}/notes", status_code=201)
async def create_note(project: str, iid: int, request: Request, body: dict):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    if _mr(request, iid) is None:
        return _not_found("Merge Request Not Found")
    if not isinstance(body.get("body"), str) or not body["body"]:
        return JSONResponse({"error": "body is missing"}, status_code=400)
    now = _now()
    with request.app.state.db.conn() as conn:
        cursor = conn.execute(
            "INSERT INTO gl_notes (iid, body, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (iid, body["body"], now, now),
        )
        row = conn.execute("SELECT * FROM gl_notes WHERE id = ?", (cursor.lastrowid,)).fetchone()
    return _note_json(row)


def _note(request: Request, iid: int, note_id: int) -> sqlite3.Row | None:
    with request.app.state.db.conn() as conn:
        return conn.execute(
            "SELECT * FROM gl_notes WHERE id = ? AND iid = ?", (note_id, iid)
        ).fetchone()


@router.put("/projects/{project:path}/merge_requests/{iid}/notes/{note_id}")
async def update_note(project: str, iid: int, note_id: int, request: Request, body: dict):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    if _note(request, iid, note_id) is None:
        return _not_found("Note Not Found")
    with request.app.state.db.conn() as conn:
        conn.execute(
            "UPDATE gl_notes SET body = ?, updated_at = ? WHERE id = ?",
            (body.get("body", ""), _now(), note_id),
        )
        row = conn.execute("SELECT * FROM gl_notes WHERE id = ?", (note_id,)).fetchone()
    return _note_json(row)


@router.delete("/projects/{project:path}/merge_requests/{iid}/notes/{note_id}")
async def delete_note(project: str, iid: int, note_id: int, request: Request):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    if _note(request, iid, note_id) is None:
        return _not_found("Note Not Found")
    with request.app.state.db.conn() as conn:
        conn.execute("DELETE FROM gl_notes WHERE id = ?", (note_id,))
    return Response(status_code=204)


@router.get("/projects/{project:path}/merge_requests/{iid}")
async def get_mr(project: str, iid: int, request: Request):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    row = _mr(request, iid)
    return _not_found("Merge Request Not Found") if row is None else _mr_json(row, single=True)


@router.get("/projects/{project:path}/pipelines/{pipeline_id}/jobs")
async def pipeline_jobs(project: str, pipeline_id: int, request: Request):
    """The jobs of a merge request's head pipeline, from what `/_admin/gitlab/pipeline-jobs` set (none by default)."""
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    row = _mr(request, pipeline_id - 5000)
    if row is None or row["pipeline"] is None:
        return _not_found("404 Not found")
    jobs = getattr(request.app.state, "gl_jobs", {})
    chosen = jobs.get(row["source_branch"], jobs.get("", []))
    return [
        {
            "id": 7000 + i,
            "name": job["name"],
            "status": job["status"],
            "failure_reason": job.get("failure_reason"),
        }
        for i, job in enumerate(chosen)
    ]


@router.get("/projects/{project:path}/merge_requests")
async def list_mrs(
    project: str,
    request: Request,
    source_branch: str = "",
    state: str = "all",
    per_page: int = 20,
    page: int = 1,
):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    with request.app.state.db.conn() as conn:
        rows = conn.execute("SELECT * FROM gl_mrs ORDER BY iid DESC").fetchall()
    found = [
        _mr_json(r, single=False)
        for r in rows
        if (state == "all" or r["state"] == state)
        and (not source_branch or r["source_branch"] == source_branch)
    ]
    return _page(found, per_page, page)


@router.post("/projects/{project:path}/merge_requests", status_code=201)
async def create_mr(project: str, request: Request, body: dict):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    source, target, title = (body.get(k) for k in ("source_branch", "target_branch", "title"))
    for name, value in (("source_branch", source), ("target_branch", target), ("title", title)):
        if not isinstance(value, str) or not value:
            return JSONResponse({"error": f"{name} is missing"}, status_code=400)
    if _flaky_mr_fails(request, source):
        return JSONResponse({"message": "500 Internal Server Error"}, status_code=500)
    now = _now()
    with request.app.state.db.conn() as conn:
        existing = conn.execute(
            "SELECT iid FROM gl_mrs WHERE source_branch = ? AND state = 'opened'", (source,)
        ).fetchone()
        if existing:
            return JSONResponse(
                {
                    "message": [
                        f"Another open merge request already exists for this source branch: !{existing['iid']}"
                    ]
                },
                status_code=409,
            )
        cursor = conn.execute(
            "INSERT INTO gl_mrs (title, description, source_branch, target_branch, pipeline, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                title,
                body.get("description", ""),
                source,
                target,
                getattr(request.app.state, "new_mr_pipeline", None),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM gl_mrs WHERE iid = ?", (cursor.lastrowid,)).fetchone()
    return _mr_json(row, single=True)


def _tree_entries() -> list[dict]:
    files = sandbox_files()
    dirs = sorted({str(p) for f in files for p in _parents(f)})
    entries = [{"name": d.rsplit("/", 1)[-1], "type": "tree", "path": d} for d in dirs]
    entries += [{"name": f.rsplit("/", 1)[-1], "type": "blob", "path": f} for f in files]
    for entry in entries:
        entry["id"] = hashlib.sha1(entry["path"].encode()).hexdigest()
        entry["mode"] = "040000" if entry["type"] == "tree" else "100644"
    return sorted(entries, key=lambda e: e["path"])


def _parents(path: str) -> list[str]:
    parts = path.split("/")[:-1]
    return ["/".join(parts[: i + 1]) for i in range(len(parts))]


@router.get("/projects/{project:path}/repository/tree")
async def get_tree(
    project: str,
    request: Request,
    ref: str = BRANCH,
    recursive: bool = False,
    per_page: int = 20,
    page: int = 1,
):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    if ref != BRANCH or not _repo_has_main():
        return _not_found("Tree Not Found")
    entries = _tree_entries()
    if not recursive:
        entries = [e for e in entries if "/" not in e["path"]]
    return _page(entries, per_page, page)


@router.get("/projects/{project:path}/repository/files/{file_path:path}/raw")
async def get_raw_file(project: str, file_path: str, request: Request, ref: str = BRANCH):
    if (missing := _only_project(project)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    target = (SANDBOX_ROOT / file_path).resolve()
    if ref != BRANCH or not target.is_relative_to(SANDBOX_ROOT.resolve()) or not target.is_file():
        return _not_found("File Not Found")
    # The content type follows the extension, so a json file comes back as json, as it does from gitlab.com.
    media = mimetypes.guess_type(target.name)[0] or "text/plain"
    return Response(target.read_bytes(), media_type=media)


@router.api_route("/projects/{rest:path}", methods=["GET", "POST", "DELETE"])
async def project_route(rest: str, request: Request):
    path, marker, sub = rest.partition("/protected_branches")
    if (missing := _only_project(path)) is not None:
        return missing
    if (failed := await _inject(request)) is not None:
        return failed
    protected: dict = request.app.state.gitlab_protected
    if not marker:
        if request.method != "GET":
            raise HTTPException(status_code=405)
        has_main = _repo_has_main()
        return {
            "path_with_namespace": PROJECT,
            "visibility": "private",
            "empty_repo": not has_main,
            "default_branch": BRANCH if has_main else None,
        }
    name = sub.strip("/")
    if request.method == "GET":
        if name not in protected:
            return JSONResponse({"message": "404 Not found"}, status_code=404)
        return protected[name]
    if request.method == "DELETE":
        if protected.pop(name, None) is None:
            return JSONResponse({"message": "404 Not found"}, status_code=404)
        return Response(status_code=204)
    form = await request.json()
    if form.get("name") in protected:
        return JSONResponse({"message": "Protected branch 'main' already exists"}, status_code=409)
    protected[form["name"]] = _protection(
        int(form.get("push_access_level", 40)), int(form.get("merge_access_level", 40))
    )
    return JSONResponse(protected[form["name"]], status_code=201)


@admin_router.post("/new-merge-request-pipeline")
def set_new_merge_request_pipeline(request: Request, body: dict):
    """Sets the pipeline status merge requests opened from now on start with (a GitLab status, or null for no CI).

    A check uses it to have CI already failing or pending when the workflow first looks. `/_admin/reset` clears it.
    """
    status = body.get("pipeline")
    if status is not None and status not in PIPELINE_STATUSES:
        return JSONResponse(
            {"error": f"pipeline is null or one of {PIPELINE_STATUSES}"}, status_code=400
        )
    request.app.state.new_mr_pipeline = status
    return {"pipeline": status}


@admin_router.post("/pipeline-jobs")
def set_pipeline_jobs(request: Request, body: dict):
    """Sets the jobs of one merge request's branch, or of every merge request when no branch is given.

    Each job is `{name, status, failure_reason?}` with a GitLab job status. `/_admin/reset` clears them.
    """
    jobs = body.get("jobs", [])
    valid = isinstance(jobs, list) and all(
        isinstance(j, dict)
        and isinstance(j.get("name"), str)
        and j.get("status") in JOB_STATUSES
        and isinstance(j.get("failure_reason", ""), str)
        for j in jobs
    )
    if not valid:
        return JSONResponse(
            {"error": f"jobs are {{name, status in {JOB_STATUSES}, failure_reason?}}"},
            status_code=400,
        )
    chosen = dict(getattr(request.app.state, "gl_jobs", {}))
    chosen[body.get("branch") or ""] = [
        {"name": j["name"], "status": j["status"], "failure_reason": j.get("failure_reason")}
        for j in jobs
    ]
    request.app.state.gl_jobs = chosen
    return {"jobs": len(jobs)}


@admin_router.post("/merge-request")
def set_merge_request(request: Request, body: dict):
    """Sets the pipeline status (a GitLab status, or null for no CI) and the state of the merge requests of a branch."""
    states = ("opened", "closed", "merged")
    if body.get("pipeline") is not None and body["pipeline"] not in PIPELINE_STATUSES:
        return JSONResponse(
            {"error": f"pipeline is null or one of {PIPELINE_STATUSES}"}, status_code=400
        )
    if "state" in body and body["state"] not in states:
        return JSONResponse({"error": f"state is one of {states}"}, status_code=400)
    with request.app.state.db.conn() as conn:
        rows = conn.execute(
            "SELECT iid FROM gl_mrs WHERE source_branch = ?", (body.get("branch"),)
        ).fetchall()
        if not rows:
            return JSONResponse({"error": "no merge request for that branch"}, status_code=404)
        for row in rows:
            if "pipeline" in body:
                conn.execute(
                    "UPDATE gl_mrs SET pipeline = ? WHERE iid = ?", (body["pipeline"], row["iid"])
                )
            if "state" in body:
                conn.execute(
                    "UPDATE gl_mrs SET state = ?, updated_at = ? WHERE iid = ?",
                    (body["state"], _now(), row["iid"]),
                )
    return {"merge_requests": [row["iid"] for row in rows]}
