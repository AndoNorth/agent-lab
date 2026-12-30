import asyncio
import contextlib
import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

import targets
from agent_runner.artifacts import RUN_ID, ArtifactError, ArtifactStore
from agent_runner.config import Settings
from agent_runner.harness import resolve_harness
from agent_runner.jobs import HarnessRefused, JobManager, reaper
from agent_runner.models import ArtifactWrite, JobRequest, PrepareRequest
from agent_runner.prepare import PrepareError, prepare
from providers.model import require_model_keys

_JOB_ID = RUN_ID


def model_keys_to_check(harness: str, model_implement: str) -> dict[str, str]:
    """The model settings whose provider key this runner must hold to start.

    The hc_dispatch harness runs the model on the dispatch host with each run's own Claude token, which the runner redeems
    from its secret handle, so no provider key is read here and a Claude model there needs none.
    """
    if harness.partition(":")[0].endswith(".hc_dispatch"):
        return {}
    return {"SFCT_MODEL_IMPLEMENT": model_implement}


def create_app(
    manager: JobManager | None = None,
    artifacts: ArtifactStore | None = None,
    artifact_key: str = "",
    mirror_root: Path = Path("/mirrors"),
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        mgr = manager
        task = None
        settings = None
        if mgr is None:
            settings = Settings.from_env()
            if not settings.git_clone_url:
                raise RuntimeError("SFCT_GIT_CLONE_URL must be set")
            require_model_keys(model_keys_to_check(settings.harness, settings.model_implement))
            mgr = JobManager(settings, resolve_harness(settings.harness, settings.canned_patch_dir))
            if mgr.refusal:
                logging.getLogger("agent_runner").error("refusing every job: %s", mgr.refusal)
            mgr.recover()
            task = asyncio.create_task(reaper(mgr))
        app.state.jobs = mgr
        if artifacts is not None and mgr.artifacts is None:
            mgr.artifacts = artifacts
        app.state.artifacts = artifacts
        app.state.mirror_root = mirror_root
        app.state.artifact_key = artifact_key
        if settings is not None:
            app.state.artifacts = mgr.artifacts = ArtifactStore(settings.artifacts_dir)
            app.state.artifact_key = settings.artifact_key
            app.state.mirror_root = settings.mirror_root
            stale = app.state.artifacts.stale_runs(settings.artifact_warn_days)
            if stale:
                logging.getLogger("agent_runner").warning(
                    "%d run(s) have artifacts older than %g days, review and clear them by hand: %s",
                    len(stale),
                    settings.artifact_warn_days,
                    ", ".join(stale[:10]),
                )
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

    @app.exception_handler(ArtifactError)
    async def artifact_error(request: Request, exc: ArtifactError):
        return JSONResponse(
            status_code=exc.status, content={"error": exc.reason, "detail": exc.detail}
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

    @app.post("/prepare")
    async def prepare_run(body: PrepareRequest, request: Request):
        """The commit a run pins, from the mirror. The mirror root is the runner's setting, never the request's."""
        try:
            return await prepare(request.app.state.mirror_root, body.target, body.max_age_h)
        except PrepareError as err:
            return JSONResponse(status_code=409, content={"error": err.reason, "message": str(err)})
        except targets.TargetError as err:
            return JSONResponse(
                status_code=400, content={"error": "unknown_target", "message": str(err)}
            )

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

    def store(request: Request) -> ArtifactStore:
        found = request.app.state.artifacts
        if found is None:
            raise ArtifactError(503, "artifact_store_unavailable")
        return found

    @app.get("/artifacts/{run_id}")
    def list_artifacts(run_id: str, request: Request):
        return {"run_id": run_id, "artifacts": store(request).listing(run_id)}

    @app.get("/artifacts/{run_id}/{name}")
    def get_artifact(run_id: str, name: str, request: Request, version: int | None = None):
        record, content = store(request).get(run_id, name, version)
        return {**record.as_dict(), "content": content}

    @app.put("/artifacts/{run_id}/{name}", status_code=201)
    def put_artifact(
        run_id: str,
        name: str,
        body: ArtifactWrite,
        request: Request,
        x_artifact_key: str | None = Header(default=None),
    ):
        """The engine's write. Session artifacts are written by the job that produced them, never over HTTP."""
        expected = request.app.state.artifact_key
        if not expected or not x_artifact_key or not hmac.compare_digest(x_artifact_key, expected):
            return JSONResponse(status_code=403, content={"error": "forbidden"})
        return (
            store(request)
            .put(run_id, name, body.content, writer="engine", step=body.step, job_id=body.job_id)
            .as_dict()
        )

    return app
