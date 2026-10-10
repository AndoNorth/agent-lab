from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError

with workflow.unsafe.imports_passed_through():
    from ticket_agent.budget import cost_usd, new_budget
    from ticket_agent.models import RunInput, RunState, RunView, Step, StepRow, StepStatus, TicketRef

INTEGRATION_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=3),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=20),
    maximum_attempts=5,
)
INTEGRATION_TIMEOUT = timedelta(seconds=20)
LLM_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)
LLM_TIMEOUT = timedelta(seconds=60)


class _StepFailed(Exception):
    """Unwinds run() after the failure has been recorded on the view."""


@workflow.defn
class TicketToMrWorkflow:
    @workflow.init
    def __init__(self, inp: RunInput) -> None:
        self._view = RunView(
            run_id=workflow.info().workflow_id,
            state=RunState.RUNNING,
            budget=new_budget(inp.preset),
        )

    @workflow.query
    def get_view(self) -> RunView:
        return self._view

    @workflow.run
    async def run(self, inp: RunInput) -> RunView:
        view = self._view
        try:
            ticket = await self._step(Step.fetch_ticket, "fetch_ticket", inp.ticket_key)
            view.ticket = TicketRef(ticket["key"], ticket["summary"], ticket["type"], ticket["priority"])

            plan = await self._step(
                Step.plan, "llm_plan", ticket, None, self._remaining("plan"), phase="plan"
            )
            impl = await self._step(
                Step.implement, "llm_implement", ticket, plan["plan_md"], None,
                self._remaining("implement"), phase="implement",
            )
            mr = await self._step(
                Step.open_mr, "open_mr", view.run_id, ticket["key"],
                f"{ticket['key']}: {ticket['summary']}", impl["summary"], impl["diff"],
            )
            comment = await self._step(
                Step.comment, "comment_ticket", ticket["key"], f"MR opened: {mr['web_url']}"
            )
        except _StepFailed:
            return view
        view.state = RunState.COMPLETED
        view.current_step = None
        view.result = {"mr_url": mr["web_url"], "comment_id": comment["comment_id"]}
        return view

    def _remaining(self, phase: str) -> int:
        budget = self._view.budget.phases[phase]
        return budget.allowance - budget.spent

    async def _step(self, step: Step, activity: str, *args: Any, phase: str | None = None) -> dict:
        view = self._view
        started = workflow.now()
        row = StepRow(step=step, status=StepStatus.running, attempts=1, started_at=started.isoformat())
        view.steps.append(row)
        view.current_step = step
        llm = phase is not None
        try:
            result = await workflow.execute_activity(
                activity,
                args=list(args),
                result_type=dict,
                start_to_close_timeout=LLM_TIMEOUT if llm else INTEGRATION_TIMEOUT,
                retry_policy=LLM_RETRY if llm else INTEGRATION_RETRY,
            )
        except ActivityError as err:
            row.status = StepStatus.failed
            row.last_error = getattr(err.cause, "message", None) or str(err)
            view.state = RunState.FAILED
            view.error = {"step": step.value, "message": row.last_error}
            raise _StepFailed() from err
        row.status = StepStatus.done
        row.duration_ms = int((workflow.now() - started).total_seconds() * 1000)
        if phase is not None:
            self._spend(phase, result["usage"], row)
        return result

    def _spend(self, phase: str, usage: dict, row: StepRow) -> None:
        tokens = usage["input_tokens"] + usage["output_tokens"]
        cost = cost_usd(usage["input_tokens"], usage["output_tokens"])
        budget = self._view.budget
        budget.phases[phase].spent += tokens
        budget.spent_tokens += tokens
        budget.cost_usd = round(budget.cost_usd + cost, 6)
        row.tokens += tokens
        row.cost_usd = round(row.cost_usd + cost, 6)
