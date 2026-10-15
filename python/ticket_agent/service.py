import asyncio
import re
import uuid

from temporalio.client import Client, WorkflowUpdateFailedError, WorkflowUpdateRPCTimeoutOrCancelledError
from temporalio.exceptions import ApplicationError
from temporalio.service import RPCError, RPCStatusCode

from ticket_agent.budget import PRESETS
from ticket_agent.models import GATE_ACTIONS, RunInput, RunState, RunSummary, RunView
from ticket_agent.workflows import TicketToMrWorkflow

_TICKET_KEY = re.compile(r"[A-Z][A-Z0-9]*-[0-9]+")
_RUN_ID = re.compile(r"run-[A-Z][A-Z0-9]*-[0-9]+-[0-9a-f]{8}")


class InvalidRequest(ValueError):
    pass


class WorkerUnavailable(Exception):
    pass


class InvalidState(Exception):
    """The action does not apply to the run's current state."""

    def __init__(self, state: str | None) -> None:
        super().__init__(f"invalid_state: {state}")
        self.state = state


class RunService:
    """Starts runs and reads their state. The wrapper API is a thin layer over this."""

    def __init__(self, client: Client, task_queue: str, query_timeout_s: float = 3.0) -> None:
        self._client = client
        self._task_queue = task_queue
        self._query_timeout_s = query_timeout_s

    async def start(self, ticket_key: str, preset: str) -> str:
        if not _TICKET_KEY.fullmatch(ticket_key):
            raise InvalidRequest("invalid ticket_key")
        if preset not in PRESETS:
            raise InvalidRequest("invalid budget_preset")
        run_id = f"run-{ticket_key}-{uuid.uuid4().hex[:8]}"
        try:
            await self._client.start_workflow(
                TicketToMrWorkflow.run, RunInput(ticket_key, preset), id=run_id, task_queue=self._task_queue
            )
        except RPCError as err:
            if err.status == RPCStatusCode.UNAVAILABLE:
                raise WorkerUnavailable() from err
            raise
        return run_id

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
        found = [
            (item.id, item.start_time, item.close_time)
            async for item in self._client.list_workflows('WorkflowType="TicketToMrWorkflow"')
        ]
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
    ticket_key = run_id.removeprefix("run-").rsplit("-", 1)[0]
    started_at = started.isoformat() if started else None
    updated_at = (closed or started).isoformat() if (closed or started) else None
    if view is None:
        return RunSummary(run_id, ticket_key, "", RunState.UNKNOWN, None, 0, 0, 0.0, started_at, updated_at)
    return RunSummary(
        run_id=run_id,
        ticket_key=ticket_key,
        summary=view.ticket.summary if view.ticket else "",
        state=view.state,
        current_step=view.current_step,
        spent_tokens=view.budget.spent_tokens,
        total_tokens=view.budget.total_tokens,
        cost_usd=view.budget.cost_usd,
        started_at=started_at,
        updated_at=updated_at,
    )
