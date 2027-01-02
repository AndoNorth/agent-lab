import asyncio
import dataclasses
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

from temporalio.api.enums.v1 import TaskQueueType
from temporalio.api.taskqueue.v1 import TaskQueue
from temporalio.api.workflowservice.v1 import DescribeTaskQueueRequest
from temporalio.client import (
    Client,
    WorkflowUpdateFailedError,
    WorkflowUpdateRPCTimeoutOrCancelledError,
)
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

import pipelines as pipelines_mod
import targets
from n8n_integration.client import IntegrationCaller
from n8n_integration.errors import IntegrationError
from n8n_integration.gateway import GatewayCaller
from n8n_integration.runner import JobRunner
from ticket_agent.budget import PRESETS, new_budget
from ticket_agent.models import (
    ACTIONS,
    TICKET_ID,
    RunInput,
    RunState,
    RunSummary,
    RunView,
    Step,
    StepStatus,
)
from ticket_agent.secrets import SecretStore
from ticket_agent.workflows import FINISHED, TicketToMrWorkflow

EFFORTS = ("low", "medium", "high", "xhigh", "max")
_TICKET_ID = re.compile(TICKET_ID)
# Runs of one ticket read when looking for the spec a spec-only run saved.
SAVED_SPEC_LOOKBACK = 20
# The same shape the harness accepts for a model name, so a bad one is refused at start and not inside a job.
_CLAUDE_MODEL = re.compile(r"[A-Za-z0-9._:/][A-Za-z0-9._:/-]{0,63}")
# A short label: letters, digits and . _ - @ and spaces, so it is safe to show and never looks like markup.
_OWNER = re.compile(r"[A-Za-z0-9._@ -]{1,40}")
RUN_ID = re.compile(rf"run-{TICKET_ID}-[0-9a-f]{{8}}")
# A run list shows the most recent runs, and every run that is still going even when it is older.
LIST_RECENT = 50
LIST_RUNNING_MAX = 50
RATE_WINDOW_S = 3600
# A worker long-polls for up to a minute, so one that polled within this long ago is alive.
POLLER_FRESH_S = 75
# `rate` is read on every run poll, so the visibility count behind it is reused for this long.
RATE_CACHE_S = 5
# Which step a pending activity belongs to. The tracker sync belongs to whatever step is running.
_ACTIVITY_STEP = {
    "fetch_ticket": Step.fetch_ticket,
    "preflight": Step.preflight,
    "prepare": Step.prepare,
    "baseline": Step.baseline,
    "investigate": Step.investigate,
    "record_feedback": Step.approve_investigation,
    "shape": Step.shape,
    "record_answers": Step.answer_decisions,
    "record_reopens": Step.approve_spec,
    "check_spec": Step.approve_spec,
    "auto_review": Step.approve_spec,
    "get_digest": Step.plan,
    "llm_plan": Step.plan,
    "plan_session": Step.plan,
    "implement": Step.implement,
    "open_mr": Step.open_mr,
    "comment_mr": Step.open_mr,
    "comment_ticket": Step.comment,
}


class InvalidRequest(ValueError):
    pass


class WorkerUnavailable(Exception):
    pass


class TicketBusy(Exception):
    """A run for this ticket is still going, and a second one would race it on the branch and the labels."""

    def __init__(self, run_id: str) -> None:
        super().__init__(f"ticket_busy: {run_id}")
        self.run_id = run_id


class TicketRefused(Exception):
    """The tracker says this ticket may not start a run, and gives the reason a person reads."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class InvalidState(Exception):
    """The action does not apply to the run's current state."""

    def __init__(self, state: str | None) -> None:
        super().__init__(f"invalid_state: {state}")
        self.state = state


class HarnessRefused(Exception):
    """The runner will not start a job, because its subscription guard found a Claude subscription or key in its environment."""


class RunnerUnavailable(Exception):
    pass


class RateLimited(Exception):
    """A start was refused by the hourly run cap (`rate_cap`) or the shared inference limit (`llm_limit`)."""

    def __init__(self, error: str, body: dict) -> None:
        super().__init__(error)
        self.error = error
        self.body = body


class ResumeLocked(Exception):
    """A resume came before the shared inference limit had cleared."""

    def __init__(self, resume_after: str | None) -> None:
        super().__init__("rate_limited")
        self.resume_after = resume_after


class RunService:
    """Starts runs and reads their state. The wrapper API is a thin layer over this."""

    def __init__(
        self,
        client: Client,
        task_queue: str,
        query_timeout_s: float = 3.0,
        harness_timeout_s: int = 900,
        runner: JobRunner | None = None,
        gateway: GatewayCaller | None = None,
        rate_cap: int = 5,
        min_llm_tokens: int = 500,
        ci_poll_s: int = 30,
        ci_wait_s: int = 0,
        ci_fix_attempts: int = 2,
        mirror_max_age_h: float = 24.0,
        check_worker: bool = True,
        secrets: SecretStore | None = None,
        registry: targets.Registry | None = None,
        harness: str | None = None,
        pipelines: pipelines_mod.Registry | None = None,
        tracker: IntegrationCaller | None = None,
    ) -> None:
        # None skips the ticket read at start, which a test with no tracker wants.
        self._tracker = tracker
        self._pipelines = pipelines
        self._secrets = secrets
        # The deployment's harness. None skips the checks that depend on it, which is what a test with no profile wants.
        self._harness = harness
        self._registry = registry
        self._client = client
        self._runner = runner
        self._gateway = gateway
        self._task_queue = task_queue
        self._query_timeout_s = query_timeout_s
        self._harness_timeout_s = harness_timeout_s
        self._rate_cap = rate_cap
        self._min_llm_tokens = min_llm_tokens
        self._ci = (ci_poll_s, ci_wait_s, ci_fix_attempts)
        self._mirror_max_age_h = mirror_max_age_h
        # A test that starts runs against a server with no worker turns the poller check off.
        self._check_worker = check_worker
        self._rate_cache: tuple[float, dict] | None = None

    def _check_token_matches_harness(self, secret_handle: str | None) -> None:
        """A token only works on the harness that runs a session on it, so refuse the mismatch at start, not after approval."""
        if self._harness is None:
            return
        needs_token = "hc_dispatch" in self._harness
        # The fake harness takes a handle so the token-leak check can run on the mock profile.
        if secret_handle is not None and not needs_token and self._harness != "fake":
            raise InvalidRequest("this deployment does not run on a Claude token")
        if secret_handle is None and needs_token:
            raise InvalidRequest("this deployment needs a Claude token to start a run")

    async def start(
        self,
        ticket_id: str,
        preset: str,
        secret_handle: str | None = None,
        claude_model: str | None = None,
        target: str | None = None,
        workdir: str | None = None,
        claude_effort: str | None = None,
        owner: str | None = None,
        pipeline: str | None = None,
        spec_template: str | None = None,
        auto_spec: bool = False,
    ) -> str:
        if not _TICKET_ID.fullmatch(ticket_id):
            raise InvalidRequest("invalid ticket_id")
        if preset not in PRESETS:
            raise InvalidRequest("invalid budget_preset")
        if claude_model is not None and not _CLAUDE_MODEL.fullmatch(claude_model):
            raise InvalidRequest("invalid claude_model")
        self._check_token_matches_harness(secret_handle)
        if owner is not None and not _OWNER.fullmatch(owner):
            raise InvalidRequest("invalid owner")
        resolved = self._resolve_target(target, workdir)
        if claude_effort is not None and claude_effort not in EFFORTS:
            raise InvalidRequest("invalid claude_effort")
        resolved_pipeline = self._resolve_pipeline(pipeline or self._target_pipeline(target))
        resolved_pipeline = self._apply_spec_choices(resolved_pipeline, spec_template, auto_spec)
        # Only checks the handle exists; the runner redeems it when the harness job starts.
        if secret_handle is not None and (
            self._secrets is None or self._secrets.expires_in(secret_handle) is None
        ):
            raise InvalidRequest("invalid secret_handle")
        await self._check_ticket_allowed(ticket_id)
        # start_workflow succeeds with no worker, and the run would then sit unseen, so a start waits for a worker.
        # That is also the more useful answer than a busy ticket, which cannot be acted on while no worker runs.
        if self._check_worker and not await self._worker_online():
            raise WorkerUnavailable()
        busy = await self._running_run(ticket_id)
        if busy:
            raise TicketBusy(busy)
        if self._runner is not None and (refusal := await self._runner.ready()):
            raise HarnessRefused(refusal)
        rate = await self.rate(fresh=True)
        if rate["used"] >= rate["cap"]:
            raise RateLimited(
                "rate_cap",
                {
                    "error": "rate_cap",
                    "used": rate["used"],
                    "cap": rate["cap"],
                    "retry_after_s": rate["resets_in_s"] or 1,
                },
            )
        # The shared limit guards the gateway, which a run on its own Claude token does not use.
        if rate["llm_blocked_until"] and secret_handle is None:
            raise RateLimited(
                "llm_limit",
                {
                    "error": "llm_limit",
                    "used": rate["window_tokens"],
                    "cap": rate["tpm_limit"],
                    "retry_after_s": max(1, _seconds_until(rate["llm_blocked_until"])),
                    "blocked_until": rate["llm_blocked_until"],
                },
            )
        # A spec-only run is how a spec gets written, so it never starts from another's.
        spec_from = (
            None
            if (resolved_pipeline or {}).get("destination") == "spec-only"
            else await self._saved_spec_run(ticket_id)
        )
        run_id = f"run-{ticket_id}-{uuid.uuid4().hex[:8]}"
        try:
            await self._client.start_workflow(
                TicketToMrWorkflow.run,
                RunInput(
                    ticket_id,
                    preset,
                    self._harness_timeout_s,
                    self._min_llm_tokens,
                    secret_handle,
                    claude_model,
                    resolved,
                    claude_effort,
                    owner,
                    resolved_pipeline,
                    mr_format=self._mr_format(target),
                    ci_poll_s=self._ci[0],
                    ci_wait_s=self._ci[1],
                    ci_fix_attempts=self._ci[2],
                    preflight=bool(
                        secret_handle and self._harness and "hc_dispatch" in self._harness
                    ),
                    prepare=bool(
                        resolved_pipeline
                        and any(s["type"] == "prepare" for s in resolved_pipeline["steps"])
                    ),
                    baseline=bool(
                        resolved_pipeline
                        and any(s["type"] == "baseline" for s in resolved_pipeline["steps"])
                    ),
                    investigate=bool(
                        resolved_pipeline
                        and any(s["type"] == "investigate" for s in resolved_pipeline["steps"])
                    ),
                    shape=bool(
                        resolved_pipeline
                        and any(s["type"] == "shape" for s in resolved_pipeline["steps"])
                    ),
                    auto_spec=auto_spec,
                    spec_from=spec_from,
                    mirror_max_age_h=self._mirror_max_age_h,
                ),
                id=run_id,
                task_queue=self._task_queue,
                memo={"preset": preset},
            )
        except RPCError as err:
            if err.status == RPCStatusCode.UNAVAILABLE:
                raise WorkerUnavailable() from err
            raise
        return run_id

    async def _check_ticket_allowed(self, ticket_id: str) -> None:
        """Refuses a ticket the tracker marks `start_refusal`. A tracker that cannot be read here is left to the run's
        own first step, which reads the ticket again and applies the same refusal."""
        if self._tracker is None:
            return
        try:
            ticket = await self._tracker.call("tracker-get-issue", {"ticket_id": ticket_id})
        except IntegrationError:
            return
        reason = ticket.get("start_refusal") if isinstance(ticket, dict) else None
        if isinstance(reason, str) and reason:
            raise TicketRefused(reason)

    def targets(self) -> dict:
        """The targets the Start page offers, without project paths or mirror names."""
        reg = self._registry or targets.load()
        offered = [p for p in self._pipelines.pipelines if p.runnable()] if self._pipelines else []
        return {
            "default": reg.default,
            "targets": [t.public() for t in reg.targets],
            "pipelines": [
                {
                    "id": p.id,
                    "name": p.name,
                    # The Start page offers a template and auto mode only for a pipeline that shapes.
                    "shapes": any(s.type == "shape" for s in p.steps),
                    "spec_template": p.spec_template,
                    "destination": p.destination,
                }
                for p in offered
            ],
            "default_pipeline": self._pipelines.default if self._pipelines else None,
            "spec_templates": [
                {"id": i, "name": n} for i, n in pipelines_mod.SPEC_TEMPLATES.items()
            ],
        }

    @staticmethod
    def _apply_spec_choices(
        pipeline: dict | None, spec_template: str | None, auto_spec: bool
    ) -> dict | None:
        """The Start choices of a speccing session: the template overrides the pipeline's own, and both apply only to
        a pipeline that shapes. Asking for either on another pipeline is refused, never silently dropped."""
        if spec_template is None and not auto_spec:
            return pipeline
        if not pipeline or not any(s["type"] == "shape" for s in pipeline["steps"]):
            raise InvalidRequest("spec_template and auto_spec need a pipeline with a shape step")
        if spec_template is not None:
            if spec_template not in pipelines_mod.SPEC_TEMPLATES:
                raise InvalidRequest("invalid spec_template")
            pipeline = {**pipeline, "spec_template": spec_template}
        return pipeline

    def _resolve_pipeline(self, name: str | None) -> dict | None:
        """The run's pipeline as plain values. None keeps the built-in flow, as before pipelines existed."""
        if self._pipelines is None:
            if name:
                raise InvalidRequest("no pipelines are configured")
            return None
        try:
            chosen = self._pipelines.get(name)
        except pipelines_mod.PipelineError as err:
            raise InvalidRequest(str(err)) from err
        if not chosen.runnable():
            raise InvalidRequest(f"pipeline {chosen.id} is not runnable yet")
        return chosen.plain()

    def _target_pipeline(self, target: str | None) -> str | None:
        """The pipeline a target names as its default, for a request that names none."""
        try:
            return (self._registry or targets.load()).get(target).pipeline or None
        except targets.TargetError:
            return None

    def _resolve_target(self, target: str | None, workdir: str | None) -> dict | None:
        """The run's target as plain values for workflow input. Nothing is looked up from the client beyond an id."""
        if target is None and workdir is None:
            return None
        reg = self._registry or targets.load()
        try:
            tgt = reg.get(target)
            rel = targets.check_workdir(workdir)
        except targets.TargetError as err:
            raise InvalidRequest(str(err)) from err
        if not tgt.write:
            raise InvalidRequest(f"target {tgt.id} is read only: a run cannot change it yet")
        return {"id": tgt.id, "project": tgt.project, "workdir": rel}

    def _mr_format(self, target: str | None) -> dict | None:
        """The target's mr block as plain values, or the default target's when the run names none."""
        try:
            tgt = (self._registry or targets.load()).get(target)
        except targets.TargetError:
            return None
        return dataclasses.asdict(tgt.mr) if tgt.mr else None

    async def _running_run(self, ticket_id: str) -> str | None:
        """The id of a run of this ticket that has not finished. The prefix also matches `HOOK-1-x`, so the suffix is checked."""
        query = f'WorkflowType="TicketToMrWorkflow" AND ExecutionStatus="Running" AND WorkflowId STARTS_WITH "run-{ticket_id}-"'
        try:
            async for item in self._client.list_workflows(query):
                if re.fullmatch(rf"run-{re.escape(ticket_id)}-[0-9a-f]{{8}}", item.id):
                    return item.id
        except RPCError as err:
            if err.status == RPCStatusCode.UNAVAILABLE:
                raise WorkerUnavailable() from err
            raise
        return None

    async def _saved_spec_run(self, ticket_id: str) -> str | None:
        """The newest completed spec-only run of this ticket that saved its approved spec, which a later run starts from.

        Only the runs the ticket's own id prefixes are read, newest first, so a ticket with a long history costs a few reads."""
        query = f'WorkflowType="TicketToMrWorkflow" AND ExecutionStatus="Completed" AND WorkflowId STARTS_WITH "run-{ticket_id}-"'
        ids: list[str] = []
        try:
            async for item in self._client.list_workflows(query, limit=SAVED_SPEC_LOOKBACK):
                if re.fullmatch(rf"run-{re.escape(ticket_id)}-[0-9a-f]{{8}}", item.id):
                    ids.append(item.id)
        except RPCError as err:
            if err.status == RPCStatusCode.UNAVAILABLE:
                raise WorkerUnavailable() from err
            raise
        views = await asyncio.gather(*(self._safe_get(run_id) for run_id in ids))
        for run_id, view in zip(ids, views, strict=True):
            if view and view.state == RunState.COMPLETED and (view.result or {}).get("spec_saved"):
                return run_id
        return None

    async def _worker_online(self) -> bool:
        """True when the task queue has a poller that polled recently. Servers that cannot say count as online."""
        request = DescribeTaskQueueRequest(
            namespace=self._client.namespace,
            task_queue=TaskQueue(name=self._task_queue),
            task_queue_type=TaskQueueType.TASK_QUEUE_TYPE_WORKFLOW,
        )
        try:
            response = await self._client.workflow_service.describe_task_queue(
                request, timeout=timedelta(seconds=self._query_timeout_s)
            )
        except RPCError as err:
            if err.status == RPCStatusCode.UNIMPLEMENTED:
                return True
            if err.status in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise WorkerUnavailable() from err
            raise
        now = time.time()
        return any(
            now - poller.last_access_time.ToSeconds() < POLLER_FRESH_S
            for poller in response.pollers
        )

    async def active(self) -> int:
        """How many runs have not finished. Visibility answers it, so it needs no worker."""
        query = 'WorkflowType="TicketToMrWorkflow" AND ExecutionStatus="Running"'
        return await self._count(query)

    async def _count(self, query: str) -> int:
        try:
            return (await self._client.count_workflows(query)).count
        except RPCError as err:
            if err.status in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise WorkerUnavailable() from err
            raise

    async def rate(self, fresh: bool = False) -> dict:
        """The run-start cap and the shared inference limit, as `GET /rate` reports them.

        The count of runs started in the last hour needs only Temporal. A gateway that cannot be reached
        marks the answer degraded and leaves the limit unknown, it never makes the call fail.
        """
        now = time.monotonic()
        if not fresh and self._rate_cache and now - self._rate_cache[0] < RATE_CACHE_S:
            return self._rate_cache[1]
        since = datetime.now(UTC) - timedelta(seconds=RATE_WINDOW_S)
        query = f'WorkflowType="TicketToMrWorkflow" AND StartTime > "{since.strftime("%Y-%m-%dT%H:%M:%SZ")}"'
        used = await self._count(query)
        resets_in = 0
        if used:
            # The cap frees up when the oldest run in the window ages out of it.
            oldest = None
            async for item in self._client.list_workflows(query, limit=max(used, 1)):
                oldest = min(item.start_time, oldest) if oldest else item.start_time
            if oldest:
                resets_in = max(
                    0, int(RATE_WINDOW_S - (datetime.now(UTC) - oldest).total_seconds())
                )
        degraded = False
        status: dict = {}
        if self._gateway is not None:
            try:
                status = await self._gateway.status()
            except IntegrationError:
                degraded = True
        result = {
            "used": used,
            "cap": self._rate_cap,
            "window_s": RATE_WINDOW_S,
            "resets_in_s": resets_in,
            "llm_blocked_until": status.get("blocked_until"),
            "window_tokens": status.get("window_tokens", 0),
            "tpm_limit": status.get("tpm_limit"),
        }
        if degraded or (self._check_worker and not await self._safe_worker_online()):
            result["degraded"] = True
        self._rate_cache = (now, result)
        return result

    async def _safe_worker_online(self) -> bool:
        try:
            return await self._worker_online()
        except WorkerUnavailable:
            return False

    async def get(self, run_id: str) -> RunView | None:
        if not RUN_ID.fullmatch(run_id):
            return None
        handle = self._client.get_workflow_handle(run_id)
        try:
            view = await asyncio.wait_for(
                handle.query(TicketToMrWorkflow.get_view), self._query_timeout_s
            )
        except (TimeoutError, RPCError) as err:
            if isinstance(err, RPCError):
                if err.status == RPCStatusCode.NOT_FOUND:
                    return None
                if err.status not in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                    raise
            return await self._degraded(run_id)
        await self._overlay(handle, view)
        return view

    async def _degraded(self, run_id: str) -> RunView | None:
        """What can be said about a run whose worker is not answering: it exists and is safe, nothing more.

        None when Temporal has no such run. Temporal itself being down is `WorkerUnavailable`, as before.
        """
        try:
            description = await asyncio.wait_for(
                self._client.get_workflow_handle(run_id).describe(), self._query_timeout_s
            )
        except (TimeoutError, RPCError) as err:
            if isinstance(err, RPCError) and err.status == RPCStatusCode.NOT_FOUND:
                return None
            raise WorkerUnavailable() from err
        memo = await description.memo()
        preset = memo.get("preset") if memo.get("preset") in PRESETS else "100k"
        ticket_id = run_id.removeprefix("run-").rsplit("-", 1)[0]
        view = RunView(
            run_id=run_id, state=RunState.UNKNOWN, budget=new_budget(preset), degraded=True
        )
        view.ticket = {"id": ticket_id, "key": ticket_id}
        return view

    async def _overlay(self, handle, view: RunView) -> None:
        """Adds what only Temporal knows while a call is failing and being retried, and the shared rate state.

        Both are best effort. A run that reads fine without them must not fail because they could not be had.
        """
        if view.state not in FINISHED:
            try:
                view.rate = {
                    k: (await self.rate())[k] for k in ("used", "cap", "llm_blocked_until")
                }
            except Exception:
                view.rate = None
        if view.state != RunState.RUNNING:
            return
        try:
            pending = (
                await asyncio.wait_for(handle.describe(), self._query_timeout_s)
            ).raw_description.pending_activities
        except Exception:
            return
        for info in pending:
            if info.attempt <= 1 and not info.last_failure.message:
                continue
            step = _ACTIVITY_STEP.get(info.activity_type.name, view.current_step)
            if step is None:
                continue
            retry_at = (
                info.next_attempt_schedule_time.ToDatetime(tzinfo=UTC)
                if info.HasField("next_attempt_schedule_time")
                else None
            )
            view.retry = {
                "step": step.value,
                "attempt": info.attempt,
                "max_attempts": info.maximum_attempts or None,
                "last_error": info.last_failure.message,
                "next_retry_at": retry_at.isoformat() if retry_at else None,
            }
            row = next(
                (
                    r
                    for r in reversed(view.steps)
                    if r.step == step and r.status == StepStatus.running
                ),
                None,
            )
            if row is not None:
                row.status = StepStatus.retrying
                row.attempts = info.attempt
            return

    async def trace(self, run_id: str, step: str, iteration: int) -> list[dict] | None:
        """The tool-call trace of a step's harness job, from the runner. None means the run or step does not exist."""
        view = await self.get(run_id)
        if view is None:
            return None
        row = next(
            (r for r in view.steps if r.step.value == step and r.iteration == iteration), None
        )
        if row is None:
            return None
        job_id = (row.detail or {}).get("job_id")
        if not job_id or self._runner is None:
            return []
        try:
            return await self._runner.trace(job_id)
        except IntegrationError as err:
            raise RunnerUnavailable() from err

    async def artifacts(self, run_id: str) -> list[dict] | None:
        """The artifacts a run has, from the runner. None means the run does not exist."""
        if not RUN_ID.fullmatch(run_id) or await self.get(run_id) is None:
            return None
        if self._runner is None:
            return []
        try:
            return await self._runner.artifacts(run_id)
        except IntegrationError as err:
            raise RunnerUnavailable() from err

    async def artifact(self, run_id: str, name: str, version: int | None) -> dict | None:
        """One artifact version with its content. None means the run or the artifact does not exist."""
        if not RUN_ID.fullmatch(run_id) or await self.get(run_id) is None or self._runner is None:
            return None
        try:
            return await self._runner.artifact(run_id, name, version)
        except IntegrationError as err:
            raise RunnerUnavailable() from err

    async def act(self, run_id: str, action: str, payload: dict | None) -> dict | None:
        """Applies an action through the workflow's `act` update. None means the run does not exist."""
        if action not in ACTIONS:
            raise InvalidRequest("unknown_action")
        if not RUN_ID.fullmatch(run_id):
            return None
        # An update to a run nobody is polling for would wait for a worker that is not there.
        if self._check_worker and not await self._worker_online():
            raise WorkerUnavailable()
        handle = self._client.get_workflow_handle(run_id)
        try:
            return await asyncio.wait_for(
                handle.execute_update(TicketToMrWorkflow.act, args=[action, payload]),
                self._query_timeout_s,
            )
        except (TimeoutError, WorkflowUpdateRPCTimeoutOrCancelledError) as err:
            raise WorkerUnavailable() from err
        except WorkflowUpdateFailedError as err:
            cause = err.cause
            if isinstance(cause, ApplicationError) and cause.type == "invalid_state":
                raise InvalidState(cause.details[0] if cause.details else None) from err
            if isinstance(cause, ApplicationError) and cause.type == "invalid_payload":
                raise InvalidRequest("invalid_payload") from err
            if isinstance(cause, ApplicationError) and cause.type == "rate_limited":
                raise ResumeLocked(cause.details[0] if cause.details else None) from err
            raise
        except RPCError as err:
            if err.status == RPCStatusCode.UNAVAILABLE:
                raise WorkerUnavailable() from err
            if err.status not in (RPCStatusCode.NOT_FOUND, RPCStatusCode.FAILED_PRECONDITION):
                raise
            # A finished run no longer takes updates, which is a state problem and not a missing run.
            view = await self.get(run_id)
            if view is None:
                return None
            raise InvalidState(view.state.value) from err

    async def list(self) -> list[RunSummary]:
        recent: list[tuple] = []
        running: list[tuple] = []
        async for item in self._client.list_workflows(
            'WorkflowType="TicketToMrWorkflow"', limit=LIST_RECENT
        ):
            recent.append((item.id, item.start_time, item.close_time))
        ids = {row[0] for row in recent}
        async for item in self._client.list_workflows(
            'WorkflowType="TicketToMrWorkflow" AND ExecutionStatus="Running"',
            limit=LIST_RUNNING_MAX,
        ):
            if item.id not in ids:
                running.append((item.id, item.start_time, item.close_time))
        found = recent + running
        found.sort(key=lambda row: row[1], reverse=True)
        views = await asyncio.gather(*(self._safe_get(run_id) for run_id, _, _ in found))
        return [
            _summarize(run_id, view, started, closed)
            for (run_id, started, closed), view in zip(found, views, strict=True)
        ]

    async def _safe_get(self, run_id: str) -> RunView | None:
        try:
            return await self.get(run_id)
        except Exception:
            # One bad run must not take down the whole list; it shows as UNKNOWN.
            return None


def _summarize(run_id, view: RunView | None, started, closed) -> RunSummary:
    ticket_id = run_id.removeprefix("run-").rsplit("-", 1)[0]
    started_at = started.isoformat() if started else None
    updated_at = (closed or started).isoformat() if (closed or started) else None
    if view is None or view.degraded:
        return RunSummary(
            run_id,
            ticket_id,
            ticket_id,
            "",
            RunState.UNKNOWN,
            None,
            None,
            None,
            None,
            started_at,
            updated_at,
        )
    ticket = view.ticket or {}
    return RunSummary(
        run_id=run_id,
        ticket_id=ticket_id,
        ticket_key=ticket.get("key") or ticket_id,
        title=ticket.get("title", ""),
        state=view.state,
        current_step=view.current_step,
        spent_tokens=view.budget.spent_tokens,
        total_tokens=view.budget.total_tokens,
        cost_usd=view.budget.cost_usd,
        started_at=started_at,
        updated_at=updated_at,
        step_started_at=_step_started_at(view),
    )


def _step_started_at(view: RunView) -> str | None:
    # A step that loops has one row per iteration, and the latest one is the current one.
    for row in reversed(view.steps):
        if row.step == view.current_step:
            return row.started_at
    return None


def _seconds_until(iso: str) -> int:
    when = datetime.fromisoformat(iso)
    when = when if when.tzinfo else when.replace(tzinfo=UTC)
    return int((when - datetime.now(UTC)).total_seconds()) + 1
