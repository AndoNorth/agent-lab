"""The slice of the GitLab REST API that scripts/seed-sandbox.sh calls, with GitLab's field names.

One project is served (`mock/sandbox`, or AIATM_MOCK_GITLAB_PROJECT): its repository is the bare git repo named by
AIATM_MOCK_GITLAB_REPO, so a push to that path is what makes the project non-empty. Branch protection is a record, and
a push to the bare repo is not refused by it. Any other project path answers 404, as an unreachable project does.
"""

import os
import subprocess

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response

router = APIRouter(prefix="/gitlab/api/v4")

PROJECT = os.environ.get("AIATM_MOCK_GITLAB_PROJECT", "mock/sandbox")
BRANCH = "main"
LEVELS = {0: "No one", 30: "Developers + Maintainers", 40: "Maintainers"}


def _repo_has_main() -> bool:
    repo = os.environ.get("AIATM_MOCK_GITLAB_REPO")
    if not repo:
        return False
    done = subprocess.run(
        ["git", "--git-dir", repo, "rev-parse", "--verify", "-q", f"refs/heads/{BRANCH}"],
        capture_output=True,
    )
    return done.returncode == 0


def _auth(request: Request) -> None:
    if len(request.headers.get("private-token", "")) < 6:
        raise HTTPException(status_code=401, detail="401 Unauthorized")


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


@router.api_route("/projects/{rest:path}", methods=["GET", "POST", "DELETE"])
async def project(rest: str, request: Request):
    _auth(request)
    path, marker, sub = rest.partition("/protected_branches")
    if path != PROJECT:
        return JSONResponse({"message": "404 Project Not Found"}, status_code=404)
    protected: dict = request.app.state.gitlab_protected
    if not marker:
        if request.method != "GET":
            raise HTTPException(status_code=405)
        return {
            "path_with_namespace": PROJECT,
            "visibility": "private",
            "empty_repo": not _repo_has_main(),
            "default_branch": BRANCH if _repo_has_main() else None,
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
