from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError

with workflow.unsafe.imports_passed_through():
    from ticket_agent.budget import cost_usd, new_budget
    from ticket_agent.models import RunInput, RunState, RunView, Step, StepRow, StepStatus, TicketRef

# What `act` accepts in each waiting state. Any other action or state is `invalid_state`.
VALID_ACTIONS = {
    RunState.AWAITING_PLAN_APPROVAL: {"approve_plan", "reject_plan"},
    RunState.AWAITING_MR_REVIEW: {"approve_mr", "request_changes"},
}
FEEDBACK_ACTIONS = {"reject_plan", "request_changes"}
MAX_FEEDBACK_CHARS = 2000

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
        self._decision: tuple[str, dict] | None = None

    @workflow.query
    def get_view(self) -> RunView:
        return self._view

    @workflow.update
    def act(self, action: str, payload: dict | None = None) -> dict:
        # Taking the decision and leaving the waiting state in one synchronous step is what makes
        # a repeated or conflicting action fail its validator instead of racing the first one.
        self._decision = (action, payload or {})
        self._view.state = RunState.RUNNING
        self._view.gate = None
        return {"state": self._view.state.value}

    @act.validator
    def _validate_act(self, action: str, payload: dict | None = None) -> None:
        state = self._view.state
        if action not in VALID_ACTIONS.get(state, ()):
            raise ApplicationError(f"{action} does not apply in {state.value}", state.value, type="invalid_state")
        if action in FEEDBACK_ACTIONS:
            feedback = (payload or {}).get("feedback")
            if not isinstance(feedback, str) or not feedback.strip() or len(feedback) > MAX_FEEDBACK_CHARS:
                raise ApplicationError(
                    f"{action} needs feedback of 1 to {MAX_FEEDBACK_CHARS} characters", type="invalid_payload"
                )

    @workflow.run
    async def run(self, inp: RunInput) -> RunView:
        view = self._view
        try:
            ticket = await self._step(Step.fetch_ticket, "fetch_ticket", inp.ticket_key)
            view.ticket = TicketRef(ticket["key"], ticket["summary"], ticket["type"], ticket["priority"])

            feedback = None
            while True:
                plan = await self._step(
                    Step.plan, "llm_plan", ticket, feedback, self._remaining("plan"),
                    phase="plan", feedback=feedback,
                )
                action, payload = await self._gate(
                    RunState.AWAITING_PLAN_APPROVAL, Step.approve_plan,
                    {"kind": "plan", "plan_md": plan["plan_md"], "confidence": plan["confidence"]},
                )
                if action == "approve_plan":
                    break
                feedback = payload["feedback"]

            commits: list[str] = []
            feedback = None
            while True:
                impl = await self._step(
                    Step.implement, "llm_implement", ticket, plan["plan_md"], feedback,
                    self._remaining("implement"), phase="implement", feedback=feedback,
                )
                mr = await self._step(
                    Step.open_mr, "open_mr", view.run_id, ticket["key"],
                    f"{ticket['key']}: {ticket['summary']}", impl["summary"], impl["diff"],
                )
                if mr["commit_sha"] not in commits:
                    commits.append(mr["commit_sha"])
                action, payload = await self._gate(
                    RunState.AWAITING_MR_REVIEW, Step.review_mr,
                    {
                        "kind": "mr", "mr_url": mr["web_url"], "summary": impl["summary"],
                        "files_changed": impl["files_changed"], "commits": len(commits),
                    },
                )
                if action == "approve_mr":
                    break
                feedback = payload["feedback"]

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

    def _new_row(self, step: Step, status: StepStatus, feedback: str | None = None) -> StepRow:
        view = self._view
        row = StepRow(
            step=step,
            iteration=sum(r.step == step for r in view.steps) + 1,
            status=status,
            attempts=1,
            started_at=workflow.now().isoformat(),
            feedback=feedback,
        )
        view.steps.append(row)
        view.current_step = step
        return row

    async def _gate(self, state: RunState, step: Step, gate: dict) -> tuple[str, dict]:
        """Waits, with no timeout, for the human decision that `act` records."""
        view = self._view
        started = workflow.now()
        row = self._new_row(step, StepStatus.waiting)
        self._decision = None
        view.state = state
        view.gate = gate
        await workflow.wait_condition(lambda: self._decision is not None)
        row.status = StepStatus.done
        row.duration_ms = int((workflow.now() - started).total_seconds() * 1000)
        return self._decision

    async def _step(
        self, step: Step, activity: str, *args: Any, phase: str | None = None, feedback: str | None = None
    ) -> dict:
        view = self._view
        started = workflow.now()
        row = self._new_row(step, StepStatus.running, feedback)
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
