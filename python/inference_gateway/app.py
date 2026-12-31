import asyncio
import logging
import os
import time
from collections.abc import Callable
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, Header, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from inference_gateway.config import Settings
from inference_gateway.gateway import Gateway
from providers.model import require_model_keys

_ID = r"[A-Za-z0-9._-]{1,128}"


class Allowance(BaseModel):
    job_id: str = Field(pattern=f"^{_ID}$")
    tokens: int = Field(ge=1, le=100_000_000)


class Limits(BaseModel):
    tokens_per_minute: int | None = Field(default=None, ge=0, le=1_000_000_000)
    max_concurrent: int | None = Field(default=None, ge=1, le=64)


def require_key(request: Request, x_integration_key: str | None = Header(default=None)) -> None:
    if not request.app.state.gateway.check_key(x_integration_key):
        raise Forbidden()


class Forbidden(Exception):
    pass


DAY_S = 86_400
log = logging.getLogger("inference_gateway")


async def _prune_daily(gateway: Gateway, days: int, clock: Callable[[], float]) -> None:
    """Deletes ledger rows older than `days` at start-up and then once a day, so the file stops growing."""
    while True:
        deleted = gateway.ledger.delete_before(clock() - days * DAY_S)
        log.info("ledger prune: deleted %d calls older than %d days", deleted, days)
        await asyncio.sleep(DAY_S)


def create_app(
    settings: Settings | None = None,
    env: dict[str, str] | None = None,
    clock: Callable[[], float] = time.time,
    transport: httpx.AsyncBaseTransport | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or Settings.from_env()
        e = os.environ if env is None else env
        if not s.integration_key:
            raise RuntimeError("SFCT_INTEGRATION_KEY must be set")
        # A model whose provider needs a key the gateway lacks stops the stack here, not in the middle of a run.
        require_model_keys(s.models, e)
        logging.basicConfig(level=logging.INFO)
        app.state.gateway = Gateway(s, e, clock=clock, transport=transport)
        prune = asyncio.create_task(
            _prune_daily(app.state.gateway, s.metrics_retention_days, clock)
        )
        yield
        prune.cancel()
        await app.state.gateway.aclose()

    app = FastAPI(title="inference-gateway", lifespan=lifespan)

    @app.exception_handler(Forbidden)
    async def forbidden(request: Request, exc: Forbidden):
        return JSONResponse(status_code=403, content={"error": "forbidden"})

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_request", "detail": [e["msg"] for e in exc.errors()]},
        )

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok"}

    # The model endpoint needs no key and is the only route a harness can use. A harness reaches it under
    # /run/<run_id>, and anything else (the plan call) names its run in the X-Run-Id header.
    @app.post("/v1/messages")
    async def messages(request: Request):
        return await request.app.state.gateway.handle(request, None)

    @app.post("/run/{run_id}/v1/messages")
    async def run_messages(run_id: str, request: Request):
        return await request.app.state.gateway.handle(request, run_id)

    @app.get("/status", dependencies=[Depends(require_key)])
    async def status(request: Request):
        return request.app.state.gateway.status()

    @app.put("/limits", dependencies=[Depends(require_key)])
    async def limits(body: Limits, request: Request):
        gw: Gateway = request.app.state.gateway
        gw.set_limits(body.tokens_per_minute, body.max_concurrent)
        return gw.status()

    @app.put("/runs/{run_id}/allowance", dependencies=[Depends(require_key)])
    async def allowance(run_id: str, body: Allowance, request: Request):
        gw: Gateway = request.app.state.gateway
        tokens = gw.ledger.set_allowance(run_id, body.job_id, body.tokens)
        return {
            "run_id": run_id,
            "job_id": body.job_id,
            "tokens": tokens,
            "used": gw.ledger.usage(run_id, body.job_id).total,
        }

    @app.get("/runs/{run_id}/usage", dependencies=[Depends(require_key)])
    async def usage(run_id: str, request: Request, job_id: str | None = None):
        u = request.app.state.gateway.ledger.usage(run_id, job_id)
        return {
            "run_id": run_id,
            "job_id": job_id,
            "input_tokens": u.input_tokens,
            "output_tokens": u.output_tokens,
            "requests": u.requests,
            "estimated": u.estimated,
        }

    @app.get("/usage/calls", dependencies=[Depends(require_key)])
    async def calls(
        request: Request,
        since: float = Query(default=0, ge=0),
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=500, ge=1, le=1000),
    ):
        """Ledger rows in pages. `next_after` is the cursor of the next page, or null on the last."""
        rows = request.app.state.gateway.ledger.calls_page(since, after, limit)
        return {"calls": rows, "next_after": rows[-1]["id"] if len(rows) == limit else None}

    return app
