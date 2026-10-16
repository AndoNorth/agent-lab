import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError
from temporalio.workflow import ActivityCancellationType

with workflow.unsafe.imports_passed_through():
    from ticket_agent import mr as mr_text
    from ticket_agent.budget import cost_usd, new_budget
    from ticket_agent.models import RunInput, RunState, RunView, Step, StepRow, StepStatus

# What `act` accepts in each waiting state. Any other action or state is `invalid_state`.
VALID_ACTIONS = {
    RunState.AWAITING_PLAN_APPROVAL: {"approve_plan", "reject_plan"},
    RunState.AWAITING_MR_REVIEW: {"approve_mr", "request_changes"},
}
FEEDBACK_ACTIONS = {"reject_plan", "request_changes"}
# `cancel` is valid in every other state, whatever the run is doing.
FINISHED = {RunState.FAILED, RunState.CANCELLED, RunState.COMPLETED, RunState.UNKNOWN}
MAX_FEEDBACK_CHARS = 2000

INTEGRATION_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=3),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=20),
    maximum_attempts=5,
)
# Each n8n HTTP node times out at 10s and an operation makes at most four calls in series, so a whole
# operation stays under this. A chain that is slow overall hits it and Temporal retries.
INTEGRATION_TIMEOUT = timedelta(seconds=45)
LLM_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=2),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=30),
    maximum_attempts=5,
)
# Above n8n's own node timeout (LLM_PLAN_TIMEOUT_S minus 10s), so the contract response arrives first.
LLM_TIMEOUT = timedelta(seconds=300)
IMPLEMENT_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=10),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=60),
    maximum_attempts=4,
)
# The runner's harness wall clock (HARNESS_TIMEOUT_S, default 900) plus 300s for clone and push.
CLONE_AND_PUSH_S = 300
IMPLEMENT_HEARTBEAT_TIMEOUT = timedelta(seconds=10)
# The one tracker write a cancel makes: a single attempt, so a tracker that is down cannot hold the run open.
CANCEL_SYNC_TIMEOUT = timedelta(seconds=10)
_SUMMARY_KEYS = ("id", "key", "title", "url", "status", "labels", "type", "priority", "project")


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
        self._digest: dict | None = None
        self._synced: str | None = None
        self._harness_timeout = timedelta(seconds=inp.harness_timeout_s + CLONE_AND_PUSH_S)
        self._flow: asyncio.Future | None = None
        self._cancelled = False

    @workflow.query
    def get_view(self) -> RunView:
        return self._view

    @workflow.update
    def act(self, action: str, payload: dict | None = None) -> dict:
        # Taking the decision and leaving the waiting state in one synchronous step is what makes
        # a repeated or conflicting action fail its validator instead of racing the first one.
        if action == "cancel":
            # The run is CANCELLED at once. The flow is stopped at whatever it is awaiting: a short activity is
            # abandoned, a running harness job is told to stop at its next heartbeat, and a gate just stops waiting.
            self._cancelled = True
            self._view.state = RunState.CANCELLED
            self._view.gate = None
            self._view.retry = None
            if self._flow is not None:
                self._flow.cancel()
            return {"state": self._view.state.value}
        self._decision = (action, payload or {})
        self._view.state = RunState.RUNNING
        self._view.gate = None
        return {"state": self._view.state.value}

    @act.validator
    def _validate_act(self, action: str, payload: dict | None = None) -> None:
        state = self._view.state
        if action == "cancel":
            if state in FINISHED:
                raise ApplicationError(f"cancel does not apply in {state.value}", state.value, type="invalid_state")
            return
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
        # The flow runs as its own task so a `cancel` update can stop it wherever it is waiting.
        self._flow = asyncio.ensure_future(self._execute(inp))
        try:
            await self._flow
        except asyncio.CancelledError:
            if not self._cancelled:
                raise
            await self._end_cancelled(inp.ticket_id)
        return self._view

    async def _end_cancelled(self, ticket_id: str) -> None:
        """The run is already CANCELLED. Close the step that was open, and put the ticket back to `ready` once."""
        view = self._view
        view.current_step = None
        for row in view.steps:
            if row.status in (StepStatus.running, StepStatus.retrying, StepStatus.waiting):
                row.status = StepStatus.failed
                row.last_error = "Cancelled"
        try:
            await workflow.execute_activity(
                "sync_tracker_status", args=[ticket_id, "ready"], result_type=dict, start_to_close_timeout=CANCEL_SYNC_TIMEOUT,
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as err:
            self._warn("tracker_sync", err, "could not put the ticket back to ready")

    async def _execute(self, inp: RunInput) -> RunView:
        view = self._view
        try:
            ticket = await self._step(Step.fetch_ticket, lambda: self._call("fetch_ticket", inp.ticket_id))
            view.ticket = {k: ticket.get(k) for k in _SUMMARY_KEYS if ticket.get(k) is not None}
            await self._sync(inp.ticket_id, "running")

            feedback = None
            while True:
                plan = await self._step(
                    Step.plan, lambda: self._plan(ticket, feedback), phase="plan", feedback=feedback
                )
                await self._sync(inp.ticket_id, "needs-input")
                action, payload = await self._gate(
                    RunState.AWAITING_PLAN_APPROVAL, Step.approve_plan,
                    {"kind": "plan", "plan_md": plan["plan_md"], "confidence": plan["confidence"]},
                )
                await self._sync(inp.ticket_id, "running")
                if action == "approve_plan":
                    break
                feedback = payload["feedback"]

            branch = f"agent/{inp.ticket_id}-{view.run_id[-8:]}"
            base = self._digest["default_branch"]
            feedback = None
            round_no = 0
            while True:
                job_id = f"{view.run_id}-implement-{sum(r.step == Step.implement for r in view.steps) + 1}"
                impl = await self._step(
                    Step.implement,
                    lambda: self._call(
                        "implement", view.run_id, job_id, ticket, plan["plan_md"], feedback,
                        base, branch, self._remaining("implement"), kind="implement",
                    ),
                    phase="implement", feedback=feedback, check=_implement_failure, job_id=job_id,
                )
                mr = await self._step(
                    Step.open_mr,
                    lambda: self._call(
                        "open_mr", inp.ticket_id, branch, mr_text.mr_title(ticket),
                        mr_text.mr_body(ticket, plan["plan_md"], impl["summary"], impl["usage"]),
                    ),
                )
                if round_no:
                    await self._comment_mr(mr["id"], round_no, feedback, impl)
                view.mr = {"id": mr["id"], "url": mr["url"], "branch": branch, "commits": impl["commit_count"]}
                await self._sync(inp.ticket_id, "in-review")
                action, payload = await self._gate(
                    RunState.AWAITING_MR_REVIEW, Step.review_mr,
                    {
                        "kind": "mr", "mr_url": mr["url"], "summary": impl["summary"],
                        "files_changed": impl["files_changed"], "commits": impl["commit_count"],
                    },
                )
                if action == "approve_mr":
                    break
                feedback = payload["feedback"]
                round_no += 1
                await self._sync(inp.ticket_id, "running")

            body = mr_text.result_comment(mr["url"], branch, impl["summary"])
            marker = mr_text.marker(view.run_id, "result")
            comment = await self._step(
                Step.comment, lambda: self._call("comment_ticket", inp.ticket_id, body, marker)
            )
            await self._sync(inp.ticket_id, "done")
        except _StepFailed:
            await self._sync(inp.ticket_id, "failed")
            return view
        view.state = RunState.COMPLETED
        view.current_step = None
        view.result = {"mr_url": mr["url"], "comment_id": comment["comment_id"]}
        return view

    async def _comment_mr(self, mr_id: str, round_no: int, feedback: str | None, impl: dict) -> None:
        """Records a rework round on the MR. Best effort: the branch already holds the work."""
        body = mr_text.rework_comment(round_no, feedback or "", impl["summary"], impl["commit_count"])
        marker = mr_text.marker(self._view.run_id, f"rework-{round_no}")
        try:
            await self._call("comment_mr", mr_id, body, marker)
        except ActivityError as err:
            self._stop_if_cancelled(err)
            self._warn("mr_comment", err)

    async def _plan(self, ticket: dict, feedback: str | None) -> dict:
        """The repo digest is read once per run, and every re-plan reuses it."""
        if self._digest is None:
            self._digest = await self._call("get_digest", ticket)
        return await self._call(
            "llm_plan", self._view.run_id, ticket, self._digest, feedback, self._remaining("plan"), kind="llm"
        )

    async def _call(self, activity: str, *args: Any, kind: str = "integration") -> dict:
        timeout, retry = {
            "integration": (INTEGRATION_TIMEOUT, INTEGRATION_RETRY),
            "llm": (LLM_TIMEOUT, LLM_RETRY),
            "implement": (self._harness_timeout, IMPLEMENT_RETRY),
        }[kind]
        return await workflow.execute_activity(
            activity,
            args=list(args),
            result_type=dict,
            start_to_close_timeout=timeout,
            retry_policy=retry,
            heartbeat_timeout=IMPLEMENT_HEARTBEAT_TIMEOUT if kind == "implement" else None,
            # A cancel stops waiting for a short call at once and lets it finish upstream with its result discarded.
            # A harness job is different: it runs for minutes on the GPU, so it is asked to stop and kills the process.
            cancellation_type=ActivityCancellationType.TRY_CANCEL if kind == "implement" else ActivityCancellationType.ABANDON,
        )

    def _stop_if_cancelled(self, err: ActivityError) -> None:
        """A cancel surfaces from an abandoned activity as an ActivityError, which must end the flow and not count as a fault."""
        if self._cancelled:
            raise asyncio.CancelledError() from err

    async def _sync(self, ticket_id: str, status: str) -> None:
        """Projects the run onto the tracker. A failure is a warning, never a failed run."""
        if status == self._synced:
            return
        try:
            await self._call("sync_tracker_status", ticket_id, status)
        except ActivityError as err:
            self._stop_if_cancelled(err)
            self._warn("tracker_sync", err, f"could not set the ticket to {status}")
        else:
            self._synced = status

    def _warn(self, kind: str, err: ActivityError, prefix: str = "") -> None:
        message = getattr(err.cause, "message", None) or str(err)
        self._view.warnings.append({"kind": kind, "message": f"{prefix}: {message}" if prefix else message})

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
        self,
        step: Step,
        body: Callable[[], Awaitable[dict]],
        *,
        phase: str | None = None,
        feedback: str | None = None,
        check: Callable[[dict], str | None] | None = None,
        job_id: str | None = None,
    ) -> dict:
        """Runs one step as a row. `check` turns a result that is a failure, not a fault, into a message."""
        view = self._view
        started = workflow.now()
        row = self._new_row(step, StepStatus.running, feedback)
        if job_id is not None:
            # Known before the job starts, so the run page can follow the trace of a job that is still running.
            row.detail = {"job_id": job_id}
        failure = None
        try:
            result = await body()
        except ActivityError as err:
            self._stop_if_cancelled(err)
            failure = getattr(err.cause, "message", None) or str(err)
        else:
            row.duration_ms = int((workflow.now() - started).total_seconds() * 1000)
            if phase is not None:
                self._spend(phase, result, row)
            failure = check(result) if check else None
        if failure is not None:
            row.status = StepStatus.failed
            row.last_error = failure
            view.state = RunState.FAILED
            view.error = {"step": step.value, "message": failure}
            raise _StepFailed()
        row.status = StepStatus.done
        return result

    def _spend(self, phase: str, result: dict, row: StepRow) -> None:
        usage = result["usage"]
        input_tokens, output_tokens = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        tokens = input_tokens + output_tokens
        cost = cost_usd(input_tokens, output_tokens, usage.get("model"))
        budget = self._view.budget
        budget.phases[phase].spent += tokens
        budget.spent_tokens += tokens
        budget.cost_usd = round(budget.cost_usd + cost, 6)
        row.tokens += tokens
        row.cost_usd = round(row.cost_usd + cost, 6)
        row.detail = {
            **(row.detail or {}), "model": usage.get("model"), "input_tokens": input_tokens, "output_tokens": output_tokens,
            # A harness job also says how many model turns and tool calls it made, a plan call has neither.
            **{k: result[k] for k in ("turns", "tool_calls") if k in result},
        }


def _implement_failure(result: dict) -> str | None:
    if result["outcome"] == "done":
        return None
    if result["outcome"] in ("needs_input", "interrupted"):
        return f"agent runner outcome {result['outcome']} is not supported in this build"
    return (result.get("failure") or {}).get("message") or "the agent failed without a reason"
