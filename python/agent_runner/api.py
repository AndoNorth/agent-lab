import asyncio
import contextlib
import logging
import re
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from agent_runner.config import Settings
from agent_runner.harness import resolve_harness
from agent_runner.jobs import HarnessRefused, JobManager, reaper
from agent_runner.models import JobRequest
from providers.model import require_model_keys

_JOB_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")


def create_app(manager: JobManager | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        mgr = manager
        task = None
        if mgr is None:
            settings = Settings.from_env()
            if not settings.git_clone_url:
                raise RuntimeError("AIATM_GIT_CLONE_URL must be set")
            require_model_keys({"AIATM_MODEL_IMPLEMENT": settings.model_implement})
            mgr = JobManager(settings, resolve_harness(settings.harness, settings.canned_patch_dir))
            if mgr.refusal:
                logging.getLogger("agent_runner").error("refusing every job: %s", mgr.refusal)
            mgr.recover()
            task = asyncio.create_task(reaper(mgr))
        app.state.jobs = mgr
        yield
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        await mgr.shutdown()

    app = FastAPI(title="agent-runner", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_request", "detail": [e["msg"] for e in exc.errors()]},
        )

    @app.exception_handler(HarnessRefused)
    async def refused(request: Request, exc: HarnessRefused):
        return JSONResponse(
            status_code=403, content={"error": "subscription_guard", "message": str(exc)}
        )

    @app.get("/healthz")
    async def healthz(request: Request):
        # A refusing runner is up but not ready, so the wrapper can refuse a run before it starts one.
        if request.app.state.jobs.refusal:
            return JSONResponse(
                status_code=503,
                content={
                    "status": "refused",
                    "error": "subscription_guard",
                    "message": request.app.state.jobs.refusal,
                },
            )
        return {"status": "ok"}

    @app.post("/jobs", status_code=202)
    async def start_job(body: JobRequest, request: Request):
        state = await request.app.state.jobs.start(body)
        return {"job_id": body.job_id, **state.model_dump()}

    @app.get("/jobs/{job_id}")
    async def get_job(job_id: str, request: Request):
        state = request.app.state.jobs.get(job_id) if _JOB_ID.fullmatch(job_id) else None
        if state is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return state

    @app.get("/jobs/{job_id}/trace")
    async def get_trace(job_id: str, request: Request):
        trace = request.app.state.jobs.trace(job_id) if _JOB_ID.fullmatch(job_id) else None
        if trace is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return {"job_id": job_id, "entries": trace}

    @app.delete("/jobs/{job_id}")
    async def cancel_job(job_id: str, request: Request):
        state = await request.app.state.jobs.cancel(job_id) if _JOB_ID.fullmatch(job_id) else None
        if state is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return state

    return app
