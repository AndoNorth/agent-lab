import asyncio
import re
import uuid

from temporalio.client import Client, WorkflowUpdateFailedError, WorkflowUpdateRPCTimeoutOrCancelledError
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from n8n_integration.errors import IntegrationError
from n8n_integration.runner import JobRunner
from ticket_agent.budget import PRESETS
from ticket_agent.models import GATE_ACTIONS, TICKET_ID, RunInput, RunState, RunSummary, RunView
from ticket_agent.workflows import TicketToMrWorkflow

_TICKET_ID = re.compile(TICKET_ID)
_RUN_ID = re.compile(rf"run-{TICKET_ID}-[0-9a-f]{{8}}")
# A run list shows the most recent runs, and every run that is still going even when it is older.
LIST_RECENT = 50
LIST_RUNNING_MAX = 50


class InvalidRequest(ValueError):
    pass


class WorkerUnavailable(Exception):
    pass


class TicketBusy(Exception):
    """A run for this ticket is still going, and a second one would race it on the branch and the labels."""

    def __init__(self, run_id: str) -> None:
        super().__init__(f"ticket_busy: {run_id}")
        self.run_id = run_id


class InvalidState(Exception):
    """The action does not apply to the run's current state."""

    def __init__(self, state: str | None) -> None:
        super().__init__(f"invalid_state: {state}")
        self.state = state


class HarnessRefused(Exception):
    """The runner will not start a job, because its subscription guard found a Claude subscription or key in its environment."""


class RunnerUnavailable(Exception):
    pass


class RunService:
    """Starts runs and reads their state. The wrapper API is a thin layer over this."""

    def __init__(
        self, client: Client, task_queue: str, query_timeout_s: float = 3.0, harness_timeout_s: int = 900, runner: JobRunner | None = None
    ) -> None:
        self._client = client
        self._runner = runner
        self._task_queue = task_queue
        self._query_timeout_s = query_timeout_s
        self._harness_timeout_s = harness_timeout_s

    async def start(self, ticket_id: str, preset: str) -> str:
        if not _TICKET_ID.fullmatch(ticket_id):
            raise InvalidRequest("invalid ticket_id")
        if preset not in PRESETS:
            raise InvalidRequest("invalid budget_preset")
        busy = await self._running_run(ticket_id)
        if busy:
            raise TicketBusy(busy)
        if self._runner is not None and (refusal := await self._runner.ready()):
            raise HarnessRefused(refusal)
        run_id = f"run-{ticket_id}-{uuid.uuid4().hex[:8]}"
        try:
            await self._client.start_workflow(
                TicketToMrWorkflow.run, RunInput(ticket_id, preset, self._harness_timeout_s), id=run_id, task_queue=self._task_queue
            )
        except RPCError as err:
            if err.status == RPCStatusCode.UNAVAILABLE:
                raise WorkerUnavailable() from err
            raise
        return run_id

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

    async def get(self, run_id: str) -> RunView | None:
        if not _RUN_ID.fullmatch(run_id):
            return None
        handle = self._client.get_workflow_handle(run_id)
        try:
            return await asyncio.wait_for(handle.query(TicketToMrWorkflow.get_view), self._query_timeout_s)
        except TimeoutError as err:
            raise WorkerUnavailable() from err
        except RPCError as err:
            if err.status == RPCStatusCode.NOT_FOUND:
                return None
            if err.status in (RPCStatusCode.UNAVAILABLE, RPCStatusCode.DEADLINE_EXCEEDED):
                raise WorkerUnavailable() from err
            raise

    async def trace(self, run_id: str, step: str, iteration: int) -> list[dict] | None:
        """The tool-call trace of a step's harness job, from the runner. None means the run or step does not exist."""
        view = await self.get(run_id)
        if view is None:
            return None
        row = next((r for r in view.steps if r.step.value == step and r.iteration == iteration), None)
        if row is None:
            return None
        job_id = (row.detail or {}).get("job_id")
        if not job_id or self._runner is None:
            return []
        try:
            return await self._runner.trace(job_id)
        except IntegrationError as err:
            raise RunnerUnavailable() from err

    async def act(self, run_id: str, action: str, payload: dict | None) -> dict | None:
        """Applies a gate action through the workflow's `act` update. None means the run does not exist."""
        if action not in GATE_ACTIONS:
            raise InvalidRequest("unknown_action")
        if not _RUN_ID.fullmatch(run_id):
            return None
        handle = self._client.get_workflow_handle(run_id)
        try:
            return await asyncio.wait_for(
                handle.execute_update(TicketToMrWorkflow.act, args=[action, payload]), self._query_timeout_s
            )
        except (TimeoutError, WorkflowUpdateRPCTimeoutOrCancelledError) as err:
            raise WorkerUnavailable() from err
        except WorkflowUpdateFailedError as err:
            cause = err.cause
            if isinstance(cause, ApplicationError) and cause.type == "invalid_state":
                raise InvalidState(cause.details[0] if cause.details else None) from err
            if isinstance(cause, ApplicationError) and cause.type == "invalid_payload":
                raise InvalidRequest("invalid_payload") from err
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
            'WorkflowType="TicketToMrWorkflow" AND ExecutionStatus="Running"', limit=LIST_RUNNING_MAX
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
    if view is None:
        return RunSummary(run_id, ticket_id, ticket_id, "", RunState.UNKNOWN, None, 0, 0, 0.0, started_at, updated_at)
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
    )
