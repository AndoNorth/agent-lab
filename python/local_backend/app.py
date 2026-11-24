import hmac
import os
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from local_backend.codehost import LocalCodeHost
from local_backend.tracker import STATUSES, FileTracker
from local_backend.util import PortError

TicketId = Annotated[str, Field(pattern=r"^[A-Za-z0-9._-]{1,64}$")]
MrId = Annotated[str, Field(min_length=1, max_length=200)]
Status = Literal[*STATUSES]


class TicketRef(BaseModel):
    ticket_id: TicketId


class ListIssues(BaseModel):
    status: Status = "ready"
    limit: int = Field(50, ge=1, le=500)
    # A name from `tracker-views`, never query text. Unset means the tracker's own default view.
    group: str | None = Field(None, max_length=64)
    sprint: str | None = Field(None, max_length=64)
    # Read past the cache once.
    refresh: bool = False


class EvictCache(BaseModel):
    # One ticket's cached reads, or every cached read when no ticket is named.
    ticket_id: TicketId | None = None


class Comment(BaseModel):
    ticket_id: TicketId
    body: str
    marker: str | None = None


class SetStatus(BaseModel):
    ticket_id: TicketId
    status: Status


class Digest(BaseModel):
    hint_paths: list[str] = []


class OpenMr(BaseModel):
    ticket_id: TicketId
    branch: str
    base: str | None = None
    title: str
    body: str = ""


class MrRef(BaseModel):
    mr_id: MrId


class MrComment(BaseModel):
    mr_id: MrId
    body: str
    marker: str | None = None


def create_app(
    tracker: FileTracker | None = None, codehost: LocalCodeHost | None = None, key: str = ""
) -> FastAPI:
    """One service for the two ports, each group of routes present only when its backend is selected."""
    app = FastAPI(title="local-backend")

    @app.exception_handler(PortError)
    async def port_error(_: Request, err: PortError):
        return JSONResponse(status_code=err.status, content=err.body())

    @app.exception_handler(RequestValidationError)
    async def bad_input(_: Request, err: RequestValidationError):
        where = ".".join(str(p) for p in err.errors()[0]["loc"][1:])
        return JSONResponse(
            status_code=400,
            content=PortError(400, f"invalid input: {where}: {err.errors()[0]['msg']}").body(),
        )

    @app.exception_handler(StarletteHTTPException)
    async def not_found(_: Request, err: StarletteHTTPException):
        return JSONResponse(
            status_code=err.status_code, content=PortError(err.status_code, str(err.detail)).body()
        )

    def require_key(x_integration_key: Annotated[str, Header()] = "") -> None:
        # compare_digest wants bytes for a non-ASCII header, and an empty key on either side never matches.
        if not key or not hmac.compare_digest(x_integration_key.encode(), key.encode()):
            raise PortError(403, "missing or wrong integration key")

    auth = [Depends(require_key)]

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "tracker": tracker is not None, "codehost": codehost is not None}

    if tracker is not None:

        @app.post("/tracker-get-issue", dependencies=auth)
        def get_issue(req: TicketRef):
            return tracker.get_issue(req.ticket_id)

        @app.post("/tracker-list-issues", dependencies=auth)
        def list_issues(req: ListIssues = ListIssues()):
            return tracker.list_issues(req.status, req.limit, req.group, req.sprint, req.refresh)

        @app.post("/tracker-views", dependencies=auth)
        def views():
            return tracker.views()

        @app.post("/tracker-cache-evict", dependencies=auth)
        def cache_evict(req: EvictCache = EvictCache()):
            return tracker.evict(req.ticket_id)

        @app.post("/tracker-comment", dependencies=auth)
        def comment(req: Comment):
            return tracker.comment(req.ticket_id, req.body, req.marker)

        @app.post("/tracker-set-status", dependencies=auth)
        def set_status(req: SetStatus):
            return tracker.set_status(req.ticket_id, req.status)

    if codehost is not None:

        @app.post("/codehost-get-digest", dependencies=auth)
        async def get_digest(req: Digest = Digest()):
            return await codehost.get_digest(req.hint_paths)

        @app.post("/codehost-open-mr", dependencies=auth)
        async def open_mr(req: OpenMr):
            return await codehost.open_mr(req.branch, req.base, req.title, req.body, req.ticket_id)

        @app.post("/codehost-get-mr", dependencies=auth)
        async def get_mr(req: MrRef):
            return await codehost.get_mr(req.mr_id)

        @app.post("/codehost-comment-mr", dependencies=auth)
        def comment_mr(req: MrComment):
            return codehost.comment_mr(req.mr_id, req.body, req.marker)

    return app


def from_env() -> FastAPI:
    """The groups follow the backend values the stack runs with, so a profile that does not use one leaves it out."""
    tracker = (
        FileTracker(Path(os.environ["AIATM_TRACKER_FILE"]))
        if os.environ.get("AIATM_TRACKER_BACKEND") == "file"
        else None
    )
    codehost = (
        LocalCodeHost(Path(os.environ.get("AIATM_LOCAL_GIT_DIR", "/local-git")))
        if os.environ.get("AIATM_CODEHOST_BACKEND") == "local"
        else None
    )
    return create_app(tracker, codehost, os.environ.get("AIATM_INTEGRATION_KEY", ""))
