import hmac
from contextlib import asynccontextmanager

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from temporalio.client import Client

from ticket_agent.config import Settings
from n8n_integration.runner import RunnerClient
from ticket_agent.service import (
    HarnessRefused,
    InvalidRequest,
    InvalidState,
    RunnerUnavailable,
    RunService,
    TicketBusy,
    WorkerUnavailable,
)


class StartRequest(BaseModel):
    ticket_id: str
    budget_preset: str


def require_key(request: Request, x_integration_key: str | None = Header(default=None)) -> None:
    expected = request.app.state.key
    if not expected or not x_integration_key or not hmac.compare_digest(x_integration_key, expected):
        raise HTTPException(status_code=403, detail="invalid integration key")


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = Settings.from_env()
        if not settings.integration_key:
            raise RuntimeError("INTEGRATION_KEY must be set")
        client = await Client.connect(settings.temporal_address)
        app.state.service = RunService(
            client, settings.task_queue, harness_timeout_s=int(settings.harness_timeout_s), runner=RunnerClient(settings.runner_url)
        )
        app.state.settings = settings
        app.state.key = settings.integration_key
        yield

    app = FastAPI(title="ticket-agent wrapper", lifespan=lifespan)

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"error": "invalid request body"})

    @app.exception_handler(InvalidRequest)
    async def invalid(request: Request, exc: InvalidRequest):
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.exception_handler(InvalidState)
    async def invalid_state(request: Request, exc: InvalidState):
        return JSONResponse(status_code=409, content={"error": "invalid_state", "state": exc.state})

    @app.exception_handler(TicketBusy)
    async def busy(request: Request, exc: TicketBusy):
        return JSONResponse(status_code=409, content={"error": "ticket_busy", "run_id": exc.run_id})

    @app.exception_handler(WorkerUnavailable)
    async def unavailable(request: Request, exc: WorkerUnavailable):
        return JSONResponse(status_code=503, content={"error": "worker_unavailable"})

    @app.exception_handler(HarnessRefused)
    async def refused(request: Request, exc: HarnessRefused):
        return JSONResponse(status_code=409, content={"error": "harness_refused", "message": str(exc)})

    @app.exception_handler(RunnerUnavailable)
    async def runner_down(request: Request, exc: RunnerUnavailable):
        return JSONResponse(status_code=503, content={"error": "runner_unavailable"})

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    @app.get("/config", dependencies=[Depends(require_key)])
    async def config(request: Request):
        """What the deployment runs, for the profile pill: the harness and the two models."""
        s = request.app.state.settings
        return {"harness": s.harness, "model_plan": s.model_plan, "model_implement": s.model_implement}

    @app.post("/runs", status_code=202, dependencies=[Depends(require_key)])
    async def start_run(body: StartRequest, request: Request):
        run_id = await request.app.state.service.start(body.ticket_id, body.budget_preset)
        return {"run_id": run_id}

    @app.get("/runs", dependencies=[Depends(require_key)])
    async def list_runs(request: Request):
        return await request.app.state.service.list()

    @app.get("/runs/{run_id}", dependencies=[Depends(require_key)])
    async def get_run(run_id: str, request: Request):
        view = await request.app.state.service.get(run_id)
        if view is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return view

    @app.get("/runs/{run_id}/trace", dependencies=[Depends(require_key)])
    async def run_trace(run_id: str, request: Request, step: str = "implement", iteration: int = 1):
        entries = await request.app.state.service.trace(run_id, step, iteration)
        if entries is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return {"entries": entries}

    @app.post("/runs/{run_id}/actions/{action}", status_code=202, dependencies=[Depends(require_key)])
    async def act(run_id: str, action: str, request: Request, payload: dict | None = Body(default=None)):
        result = await request.app.state.service.act(run_id, action, payload)
        if result is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return result

    return app
