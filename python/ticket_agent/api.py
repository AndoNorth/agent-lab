import asyncio
import hmac
import json
import logging
import os
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StrictInt
from temporalio.client import Client

import pipelines as pipelines_mod
from engine_version import engine_version
from n8n_integration.client import IntegrationClient
from n8n_integration.errors import IntegrationError
from n8n_integration.gateway import GatewayClient
from n8n_integration.runner import RunnerClient
from ticket_agent import loop_metrics, resource_metrics
from ticket_agent import metrics as metrics_mod
from ticket_agent import snapshots as snapshot_mod
from ticket_agent.config import Settings
from ticket_agent.metrics import GROUPS, InvalidQuery, MetricsStore, index_run, job_id_of
from ticket_agent.models import RunView
from ticket_agent.resource_metrics import run_resources
from ticket_agent.secrets import MAX_TTL_S, MAX_USES, SecretStore
from ticket_agent.service import (
    RUN_ID,
    HarnessRefused,
    InvalidRequest,
    InvalidState,
    RateLimited,
    ResumeLocked,
    RunnerUnavailable,
    RunService,
    TicketBusy,
    TicketRefused,
    WorkerUnavailable,
)

# An action payload is a feedback text, a few answers or a token count, so this is generous.
MAX_PAYLOAD_CHARS = 20_000
# A fresh metrics database is filled from the artifact store at startup, and the runner may start after the wrapper.
REBUILD_TRIES = 6
REBUILD_WAIT_S = 10

log = logging.getLogger(__name__)


class StartRequest(BaseModel):
    ticket_id: str
    budget_preset: str
    secret_handle: str | None = None
    claude_model: str | None = None
    target: str | None = None
    workdir: str | None = None
    claude_effort: str | None = None
    owner: str | None = None
    pipeline: str | None = None
    spec_template: str | None = None
    auto_spec: bool = False


class SecretBody(BaseModel):
    value: str
    uses: StrictInt = Field(default=1, ge=1, le=MAX_USES)
    ttl_s: StrictInt | None = Field(default=None, ge=1, le=MAX_TTL_S)


def require_key(request: Request, x_integration_key: str | None = Header(default=None)) -> None:
    expected = request.app.state.key
    if (
        not expected
        or not x_integration_key
        or not hmac.compare_digest(x_integration_key, expected)
    ):
        raise HTTPException(status_code=403, detail={"error": "forbidden"})


class ClientLimiter:
    """Sliding one-minute window per client id, so one browser cannot flood the unauthenticated webhooks."""

    def __init__(self, per_min: int, clock=time.monotonic) -> None:
        self._per_min = per_min
        self._clock = clock
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client: str) -> bool:
        if self._per_min <= 0:
            return True
        now = self._clock()
        hits = self._hits[client]
        while hits and hits[0] <= now - 60:
            hits.popleft()
        if len(hits) >= self._per_min:
            return False
        hits.append(now)
        return True


def limit_client(request: Request, x_client_id: str | None = Header(default=None)) -> None:
    """Counts only calls that carry an X-Client-Id, which n8n sets from the first x-forwarded-for hop."""
    if x_client_id and not request.app.state.limiter.allow(x_client_id[:64]):
        raise HTTPException(status_code=429, detail={"error": "rate_limited"})


def require_redeem_access(
    request: Request, x_integration_key: str | None = Header(default=None)
) -> None:
    """The integration key, or the redeem-only key when one is set. Only the two handle routes use this."""
    redeem = request.app.state.redeem_key
    if redeem and x_integration_key and hmac.compare_digest(x_integration_key, redeem):
        return
    require_key(request, x_integration_key)


async def _fill_metrics(store: MetricsStore, runner, gateway) -> None:
    """Fills a database that was made just now from every run the artifact store holds. Best effort: the rebuild
    command does the same by hand."""
    for _ in range(REBUILD_TRIES):
        try:
            count = await metrics_mod.rebuild(store, runner, gateway)
        except IntegrationError as err:
            log.warning("metrics rebuild waits for the runner: %s", err)
            await asyncio.sleep(REBUILD_WAIT_S)
            continue
        log.info("metrics database filled with %d runs", count)
        return
    log.warning("metrics database left empty: run python -m ticket_agent.metrics rebuild")


async def _prune_metrics(
    store: MetricsStore, days: int, snapshots: Path | None = None, interval_s: float = 86_400
) -> None:
    """Deletes metrics rows past the retention at start-up and then once a day, so the file stops growing.

    The month just ended is snapshotted first, and its rows stay until that snapshot exists."""
    while True:
        try:
            keep_from = snapshot_mod.write_due(store, snapshots) if snapshots else None
            deleted = store.prune(days, keep_from)
            log.info(
                "metrics prune: deleted %d rows older than %d days (%s)",
                sum(deleted.values()),
                days,
                ", ".join(f"{t} {n}" for t, n in deleted.items() if n),
            )
        except Exception:
            log.exception("metrics prune failed")
        await asyncio.sleep(interval_s)


def _live_answer(view: RunView, indexed: dict | None) -> dict:
    """One run's metrics from its live view, with the ledger totals the index holds for its rows."""
    ledger = {(r["step"], r["iteration"]): r for r in (indexed or {}).get("steps", [])}
    rows = []
    for r in view.steps:
        plain = {
            "step": r.step.value,
            "iteration": r.iteration,
            "status": r.status.value,
            "attempts": r.attempts,
            "started_at": r.started_at,
            "duration_ms": r.duration_ms,
            "tokens": r.tokens,
            "cost_usd": r.cost_usd,
            "last_error": r.last_error,
            "detail": r.detail,
        }
        known = ledger.get((plain["step"], plain["iteration"])) or {}
        plain["job_id"] = job_id_of(view.run_id, plain)
        plain["ledger_input_tokens"] = known.get("ledger_input_tokens")
        plain["ledger_output_tokens"] = known.get("ledger_output_tokens")
        del plain["detail"]
        rows.append(plain)
    return metrics_mod.run_answer(
        view.run_id,
        view.state.value,
        "step_rows",
        rows,
        view.budget.spent_tokens,
        view.budget.cost_usd,
    )


def _with_resources(store: MetricsStore, answer: dict) -> dict:
    return {
        **answer,
        **run_resources(store, answer["run_id"], answer["outcome"] in metrics_mod.ENDED),
    }


def create_app() -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings = Settings.from_env()
        if not settings.integration_key:
            raise RuntimeError("SFCT_INTEGRATION_KEY must be set")
        client = await Client.connect(settings.temporal_address)
        runner = RunnerClient(settings.runner_url)
        gateway = GatewayClient(settings.inference_url, settings.integration_key)
        app.state.runner = runner
        app.state.gateway = gateway
        app.state.metrics = MetricsStore(settings.metrics_db_path or ":memory:")
        filling = (
            asyncio.ensure_future(_fill_metrics(app.state.metrics, runner, gateway))
            if app.state.metrics.fresh
            else None
        )
        pruning = asyncio.ensure_future(
            _prune_metrics(
                app.state.metrics,
                settings.metrics_retention_days,
                Path(settings.metrics_snapshot_dir) if settings.metrics_snapshot_dir else None,
            )
        )
        app.state.service = RunService(
            client,
            settings.task_queue,
            harness_timeout_s=int(settings.harness_timeout_s),
            runner=runner,
            gateway=gateway,
            rate_cap=settings.rate_cap_per_hour,
            min_llm_tokens=settings.min_llm_tokens,
            ci_poll_s=settings.ci_poll_s,
            ci_wait_s=settings.ci_wait_s,
            ci_fix_attempts=settings.ci_fix_attempts,
            mirror_max_age_h=settings.mirror_max_age_h,
            secrets=app.state.secrets,
            harness=settings.harness,
            pipelines=pipelines_mod.load_dir(settings.pipelines_dir)
            if settings.pipelines_dir
            else None,
            tracker=IntegrationClient(settings.tracker_base_url, settings.integration_key),
        )
        app.state.settings = settings
        app.state.snapshots = (
            Path(settings.metrics_snapshot_dir) if settings.metrics_snapshot_dir else None
        )
        app.state.key = settings.integration_key
        app.state.redeem_key = settings.redeem_key
        yield
        pruning.cancel()
        if filling is not None:
            filling.cancel()
        app.state.metrics.close()

    app = FastAPI(title="ticket-agent wrapper", lifespan=lifespan)
    app.state.secrets = SecretStore()
    app.state.limiter = ClientLimiter(int(os.environ.get("SFCT_CLIENT_RATE_PER_MIN", "30")))
    app.state.redeem_key = ""
    app.state.metrics = None
    app.state.snapshots = None
    app.state.runner = None
    app.state.gateway = None

    @app.exception_handler(RequestValidationError)
    async def bad_request(request: Request, exc: RequestValidationError):
        return JSONResponse(status_code=400, content={"error": "invalid request body"})

    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        # The body is always {error}, so a caller reads one shape for every refusal.
        content = exc.detail if isinstance(exc.detail, dict) else {"error": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content=content)

    @app.exception_handler(RateLimited)
    async def limited(request: Request, exc: RateLimited):
        return JSONResponse(
            status_code=429,
            content=exc.body,
            headers={"Retry-After": str(exc.body.get("retry_after_s", 1))},
        )

    @app.exception_handler(ResumeLocked)
    async def resume_locked(request: Request, exc: ResumeLocked):
        return JSONResponse(
            status_code=409,
            content={"error": "rate_limited", "state": "PAUSED", "resume_after": exc.resume_after},
        )

    @app.exception_handler(InvalidRequest)
    async def invalid(request: Request, exc: InvalidRequest):
        return JSONResponse(status_code=400, content={"error": str(exc)})

    @app.exception_handler(InvalidState)
    async def invalid_state(request: Request, exc: InvalidState):
        return JSONResponse(status_code=409, content={"error": "invalid_state", "state": exc.state})

    @app.exception_handler(TicketBusy)
    async def busy(request: Request, exc: TicketBusy):
        return JSONResponse(status_code=409, content={"error": "ticket_busy", "run_id": exc.run_id})

    @app.exception_handler(TicketRefused)
    async def ticket_refused(request: Request, exc: TicketRefused):
        return JSONResponse(
            status_code=403, content={"error": "ticket_refused", "message": exc.reason}
        )

    @app.exception_handler(WorkerUnavailable)
    async def unavailable(request: Request, exc: WorkerUnavailable):
        return JSONResponse(status_code=503, content={"error": "worker_unavailable"})

    @app.exception_handler(HarnessRefused)
    async def refused(request: Request, exc: HarnessRefused):
        return JSONResponse(
            status_code=409, content={"error": "harness_refused", "message": str(exc)}
        )

    @app.exception_handler(RunnerUnavailable)
    async def runner_down(request: Request, exc: RunnerUnavailable):
        return JSONResponse(status_code=503, content={"error": "runner_unavailable"})

    @app.exception_handler(InvalidQuery)
    async def invalid_query(request: Request, exc: InvalidQuery):
        return JSONResponse(status_code=422, content={"error": exc.error, "allowed": exc.allowed})

    @app.exception_handler(loop_metrics.UnknownProject)
    async def unknown_project(request: Request, exc: loop_metrics.UnknownProject):
        return JSONResponse(
            status_code=404, content={"error": "unknown_project", "known": exc.known}
        )

    @app.get("/healthz")
    async def healthz():
        return {"status": "ok", "engine_version": engine_version()}

    @app.get("/config", dependencies=[Depends(require_key)])
    async def config(request: Request):
        """What the deployment runs, for the profile pill: the harness and the two models."""
        s = request.app.state.settings
        return {
            "engine_version": engine_version(),
            "harness": s.harness,
            "model_plan": s.model_plan,
            "model_implement": s.model_implement,
        }

    @app.get("/targets", dependencies=[Depends(require_key)])
    async def get_targets(request: Request):
        return request.app.state.service.targets()

    @app.post("/runs", status_code=202, dependencies=[Depends(require_key), Depends(limit_client)])
    async def start_run(body: StartRequest, request: Request):
        run_id = await request.app.state.service.start(
            body.ticket_id,
            body.budget_preset,
            body.secret_handle,
            body.claude_model,
            body.target,
            body.workdir,
            body.claude_effort,
            body.owner,
            body.pipeline,
            body.spec_template,
            body.auto_spec,
        )
        return {"run_id": run_id}

    @app.post(
        "/secrets", status_code=201, dependencies=[Depends(require_key), Depends(limit_client)]
    )
    async def put_secret(body: SecretBody, request: Request):
        store: SecretStore = request.app.state.secrets
        try:
            handle = store.put(body.value, body.uses, body.ttl_s)
        except OverflowError:
            return JSONResponse(status_code=503, content={"error": "secret_store_full"})
        return {"handle": handle, "expires_in_s": body.ttl_s or int(store.ttl_s)}

    @app.post("/secrets/{handle}/redeem", dependencies=[Depends(require_redeem_access)])
    async def redeem_secret(handle: str, request: Request):
        value = request.app.state.secrets.redeem(handle)
        if value is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return {"value": value}

    @app.delete("/secrets/{handle}", status_code=204, dependencies=[Depends(require_key)])
    async def revoke_secret(handle: str, request: Request):
        """Idempotent: a handle that is already gone is the state the caller wants."""
        request.app.state.secrets.revoke(handle)

    @app.get("/secrets/{handle}", dependencies=[Depends(require_redeem_access)])
    async def secret_status(handle: str, request: Request):
        """What is left of a handle, never its value: lets a check see that a runner redeemed it."""
        store: SecretStore = request.app.state.secrets
        uses_left = store.uses_left(handle)
        if uses_left is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return {"uses_left": uses_left, "expires_in_s": int(store.expires_in(handle) or 0)}

    @app.get("/rate", dependencies=[Depends(require_key)])
    async def rate(request: Request):
        return await request.app.state.service.rate(fresh=True)

    @app.get("/runs/active", dependencies=[Depends(require_key)])
    async def active_runs(request: Request):
        return {"active": await request.app.state.service.active()}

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

    @app.get("/runs/{run_id}/artifacts", dependencies=[Depends(require_key)])
    async def run_artifacts(run_id: str, request: Request):
        found = await request.app.state.service.artifacts(run_id)
        if found is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return {"run_id": run_id, "artifacts": found}

    @app.get("/runs/{run_id}/artifacts/{name}", dependencies=[Depends(require_key)])
    async def run_artifact(run_id: str, name: str, request: Request, version: int | None = None):
        found = await request.app.state.service.artifact(run_id, name, version)
        if found is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return found

    def metrics_store(request: Request) -> MetricsStore:
        store = request.app.state.metrics
        if store is None:
            raise HTTPException(status_code=503, detail={"error": "metrics_unavailable"})
        return store

    async def live_states(request: Request) -> list[tuple[str, str]] | None:
        """Each listed run's id and state, for the runs in flight. None when Temporal cannot be read."""
        try:
            return [(s.run_id, s.state.value) for s in await request.app.state.service.list()]
        except Exception as err:
            log.warning("runs in flight unread: %s", err)
            return None

    @app.post("/metrics/runs/{run_id}", dependencies=[Depends(require_key)])
    async def index_metrics(run_id: str, request: Request):
        """Indexes a run's record and workspace events. The worker calls it each time it writes the record."""
        store = metrics_store(request)
        if not RUN_ID.fullmatch(run_id) or request.app.state.runner is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        try:
            found = await index_run(
                store, request.app.state.runner, request.app.state.gateway, run_id
            )
        except IntegrationError as err:
            raise RunnerUnavailable() from err
        if found is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return found

    @app.get("/metrics/summary", dependencies=[Depends(require_key)])
    async def metrics_summary(request: Request, window: str = "24h"):
        store = metrics_store(request)
        metrics_mod.window_s(window)
        return store.summary(window, await live_states(request))

    @app.get("/metrics/flow", dependencies=[Depends(require_key)])
    async def metrics_flow(request: Request, window: str = "7d"):
        store = metrics_store(request)
        metrics_mod.window_s(window)
        return store.flow(window, await live_states(request))

    @app.get("/metrics/cost", dependencies=[Depends(require_key)])
    async def metrics_cost(request: Request, window: str = "30d", by: str = "run"):
        return metrics_store(request).cost(window, by)

    @app.post("/metrics/samples", dependencies=[Depends(require_key)])
    async def metrics_samples(report: resource_metrics.Report, request: Request):
        """Stores one report of the host sampler, which runs on the lab host."""
        return resource_metrics.ingest(metrics_store(request), report)

    @app.get("/metrics/resources", dependencies=[Depends(require_key)])
    async def metrics_resources(request: Request, window: str = "1h", by: str = "host"):
        return resource_metrics.resources(metrics_store(request), window, by)

    @app.get("/metrics/projects", dependencies=[Depends(require_key)])
    async def metrics_projects(request: Request, window: str = "30d"):
        return loop_metrics.projects(metrics_store(request), window)

    @app.get("/metrics/loops", dependencies=[Depends(require_key)])
    async def metrics_loops(
        request: Request, window: str = "30d", project: str | None = None, by: str = "kind"
    ):
        return loop_metrics.loops(metrics_store(request), window, project, by)

    @app.get("/metrics/tools", dependencies=[Depends(require_key)])
    async def metrics_tools(
        request: Request, window: str = "30d", project: str | None = None, by: str = "tool"
    ):
        return loop_metrics.tools(metrics_store(request), window, project, by)

    @app.get("/metrics/projects/{project}/report", dependencies=[Depends(require_key)])
    async def metrics_project_report(request: Request, project: str, window: str = "30d"):
        return loop_metrics.report(metrics_store(request), window, project)

    @app.get("/metrics/report", dependencies=[Depends(require_key)])
    async def metrics_report(request: Request, project: str | None = None, window: str = "30d"):
        """The same report for the webhook group, whose one path takes the project as a query value."""
        if project is None:
            raise InvalidQuery("invalid_project", ["a layer name"])
        return loop_metrics.report(metrics_store(request), window, project)

    @app.get("/metrics/workspace", dependencies=[Depends(require_key)])
    async def metrics_workspace(request: Request, window: str = "30d"):
        return metrics_store(request).workspace(window)

    @app.get("/metrics/snapshots/latest", dependencies=[Depends(require_key)])
    @app.get("/metrics/snapshot", dependencies=[Depends(require_key)])
    async def metrics_snapshot(request: Request):
        """The latest monthly snapshot. The second path is the one the webhook's `group=snapshot` forwards to."""
        folder = request.app.state.snapshots
        found = snapshot_mod.latest(folder) if folder else None
        if found is None:
            raise HTTPException(status_code=404, detail={"error": "no_snapshot"})
        return found

    @app.get("/metrics/{group}", dependencies=[Depends(require_key)])
    async def metrics_unknown(group: str):
        raise InvalidQuery("invalid_group", GROUPS)

    @app.get("/runs/{run_id}/metrics", dependencies=[Depends(require_key)])
    async def run_metrics(run_id: str, request: Request):
        """An ended run from the index, and a run in flight from its live view, which is fresher."""
        store = metrics_store(request)
        indexed = store.run(run_id) if RUN_ID.fullmatch(run_id) else None
        if indexed is not None and indexed["outcome"] in metrics_mod.ENDED:
            return _with_resources(store, indexed)
        try:
            view = await request.app.state.service.get(run_id)
        except WorkerUnavailable:
            if indexed is None:
                raise
            return _with_resources(store, indexed)
        if view is not None and not view.degraded:
            return _with_resources(store, _live_answer(view, indexed))
        if indexed is not None:
            return _with_resources(store, indexed)
        return JSONResponse(status_code=404, content={"error": "not_found"})

    @app.post(
        "/runs/{run_id}/actions/{action}", status_code=202, dependencies=[Depends(require_key)]
    )
    async def act(
        run_id: str, action: str, request: Request, payload: dict | None = Body(default=None)
    ):
        if payload is not None and len(json.dumps(payload)) > MAX_PAYLOAD_CHARS:
            raise InvalidRequest("invalid_payload")
        result = await request.app.state.service.act(run_id, action, payload)
        if result is None:
            return JSONResponse(status_code=404, content={"error": "not_found"})
        return result

    return app
