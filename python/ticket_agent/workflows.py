import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from temporalio import workflow
from temporalio.common import RetryPolicy
from temporalio.exceptions import ActivityError, ApplicationError, CancelledError, RetryState
from temporalio.workflow import ActivityCancellationType

with workflow.unsafe.imports_passed_through():
    from agent_runner.spec import AUTO_THRESHOLD, AUTO_TURNS
    from ticket_agent import mr as mr_text
    from ticket_agent.budget import cost_usd, counted_tokens, default_extend_tokens, new_budget
    from ticket_agent.models import RunInput, RunState, RunView, Step, StepRow, StepStatus

# What `act` accepts in each waiting state. Any other action or state is `invalid_state`.
VALID_ACTIONS = {
    RunState.AWAITING_ANSWER: {"answer"},
    RunState.AWAITING_INVESTIGATION_APPROVAL: {"approve_investigation", "request_changes"},
    RunState.AWAITING_DECISIONS: {"answer_decisions"},
    RunState.AWAITING_SPEC_APPROVAL: {"approve_spec", "request_changes", "reopen_decisions"},
    RunState.AWAITING_PLAN_APPROVAL: {"approve_plan", "reject_plan"},
    RunState.AWAITING_MR_REVIEW: {"approve_mr", "request_changes"},
    RunState.RUNNING: {"pause"},
    RunState.PAUSED: {"resume"},
    RunState.BUDGET_EXCEEDED: {"extend_budget"},
    RunState.FAILED: {"restart"},
}
# Runs started before the guardrails existed do not know these, and answer `invalid_state` to them.
GUARDRAIL_ACTIONS = {"pause", "resume", "extend_budget"}
# A run that started before a failure could be restarted ended in FAILED, so it never takes `restart`.
RESTART_ACTIONS = {"restart"}
MAX_EXTEND_TOKENS = 10_000_000
FEEDBACK_ACTIONS = {"reject_plan", "request_changes"}
# `cancel` is valid in every other state, whatever the run is doing. FAILED is not finished: it waits for a restart or a cancel.
FINISHED = {RunState.CANCELLED, RunState.COMPLETED, RunState.UNKNOWN}
# How many times a person may send the findings back. After that they can approve or cancel.
MAX_INVESTIGATION_REWORKS = 3
# Rounds of decisions a person answers, and times the spec may be sent back. After either cap the spec can only be
# approved, or the run cancelled.
MAX_DECISION_ROUNDS = 3
MAX_SPEC_REVISIONS = 3
SIZES = ("small", "medium", "large")
MAX_FEEDBACK_CHARS = 2000
MAX_ANSWER_CHARS = 2000
# A phase may stop to ask this many times. After that the model is told to state assumptions instead.
MAX_QUESTION_ROUNDS = 2
MAX_QUESTIONS = 5
MAX_QUESTION_CHARS = 300
# The outcome of each model-backed phase that means "I have questions".
_ASKS = {"plan": "questions", "implement": "needs_input"}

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
# Above n8n's own node timeout (SFCT_LLM_PLAN_TIMEOUT_S minus 10s), so the contract response arrives first.
LLM_TIMEOUT = timedelta(seconds=300)
IMPLEMENT_RETRY = RetryPolicy(
    initial_interval=timedelta(seconds=10),
    backoff_coefficient=2.0,
    maximum_interval=timedelta(seconds=60),
    maximum_attempts=4,
)
# The runner's harness wall clock (SFCT_HARNESS_TIMEOUT_S, default 900) plus 300s for clone and push.
CLONE_AND_PUSH_S = 300
IMPLEMENT_HEARTBEAT_TIMEOUT = timedelta(seconds=10)
# The one tracker write a cancel makes: a single attempt, so a tracker that is down cannot hold the run open.
CANCEL_SYNC_TIMEOUT = timedelta(seconds=10)
_SUMMARY_KEYS = (
    "id",
    "key",
    "title",
    "url",
    "status",
    "labels",
    "type",
    "priority",
    "project",
    "read_only",
    "team",
    "tracker_status",
)


class _StepFailed(Exception):
    """Unwinds run() after the failure has been recorded on the view."""


# The most of the failing checks' own summaries that goes back to the agent as feedback.
_CI_SUMMARY_CHARS = 1500


@workflow.defn
class TicketToMrWorkflow:
    @workflow.init
    def __init__(self, inp: RunInput) -> None:
        # A run that started before the budget was sized for plan sessions keeps the old split and counts cache reads
        # in full, so its history replays to the same budget gates.
        self._before_plan_sessions = not workflow.patched("plan-session-budget")
        self._view = RunView(
            run_id=workflow.info().workflow_id,
            state=RunState.RUNNING,
            budget=new_budget(inp.preset, before_plan_sessions=self._before_plan_sessions),
            own_claude_token=bool(inp.secret_handle),
            owner=inp.owner,
            pipeline=inp.pipeline,
        )
        self._decision: tuple[str, dict] | None = None
        self._digest: dict | None = None
        # What the baseline step found, shown at the plan and spec gates. None when the run has no baseline step.
        self._baseline: dict | None = None
        self._synced: str | None = None
        self._harness_timeout = timedelta(seconds=inp.harness_timeout_s + CLONE_AND_PUSH_S)
        self._flow: asyncio.Future | None = None
        self._cancelled = False
        self._ticket_id = inp.ticket_id
        # With a run token the plan is a harness session, so its row has a tool-call trace like the other sessions.
        self._plan_session = bool(inp.secret_handle)
        self._target = inp.target
        # Marks the runs that started with the guardrails, so a history recorded before them still replays.
        self._guardrails = workflow.patched("guardrails")
        self._restartable = workflow.patched("restart")
        # Marks the runs where a cancel ends the flow at any activity it awaited (`_stop_if_cancelled`). A history
        # recorded before it went on past such a cancel and must still replay, a closed one too, since a query replays it.
        self._cancel_ends_flow = workflow.patched("cancel-ends-flow")
        self._min_llm_tokens = inp.min_llm_tokens
        self._resumed = False
        self._rounds = {"plan": 0, "implement": 0}
        self._answers: dict[str, list[dict]] = {"plan": [], "implement": []}
        self._investigation_reworks = 0
        self._spec_revisions = 0
        # The AI workspace build of the first job that reported one, written to run.json.
        self._workspace: dict | None = None
        # What the run record keeps for learning: each gate action with its time, and the decision answers that
        # departed from the recommendation.
        self._gate_actions: list[dict] = []
        self._overrides = 0
        self._decision_answers = 0
        # Of the newest spec.json: its decision counts, and what auto mode did with it.
        self._spec_counts: dict | None = None
        self._auto: dict | None = None
        # Set once a spec is approved: the body that stands in for the plan.
        self._spec_plan: str | None = None
        # The version of spec.md that was approved, and where a spec-only run saved it: {spec_md_version, comment_id}.
        self._spec_version: int | None = None
        self._spec_saved: dict | None = None
        # The spec-only run this run's spec came from, when it skipped shaping.
        self._spec_from: str | None = None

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
            self._view.pause = None
            self._view.pause_requested = False
            # A failed run that is cancelled is not failed any more, and its failed row keeps the message.
            self._view.error = None
            if self._flow is not None:
                self._flow.cancel()
            return {"state": self._view.state.value}
        if action == "pause":
            # Taken at the next step boundary, so a step in flight finishes. Asking twice is the same as once.
            self._view.pause_requested = True
            return {"state": self._view.state.value}
        if action == "resume":
            self._resumed = True
            self._view.pause = None
            self._view.state = RunState.RUNNING
            return {"state": self._view.state.value}
        self._gate_actions.append(
            {"action": action, "by": self._view.owner, "at": workflow.now().isoformat()}
        )
        self._decision = (action, payload or {})
        self._view.state = RunState.RUNNING
        self._view.gate = None
        return {"state": self._view.state.value}

    @act.validator
    def _validate_act(self, action: str, payload: dict | None = None) -> None:
        state = self._view.state
        if action == "cancel":
            if state in FINISHED:
                raise ApplicationError(
                    f"cancel does not apply in {state.value}", state.value, type="invalid_state"
                )
            return
        valid = VALID_ACTIONS.get(state, set())
        if not self._guardrails:
            valid = valid - GUARDRAIL_ACTIONS
        if not self._restartable:
            valid = valid - RESTART_ACTIONS
        if (
            state == RunState.AWAITING_INVESTIGATION_APPROVAL
            and self._investigation_reworks >= MAX_INVESTIGATION_REWORKS
        ):
            valid = valid - {"request_changes"}
        if state == RunState.AWAITING_SPEC_APPROVAL and self._spec_revisions >= MAX_SPEC_REVISIONS:
            valid = valid - {"request_changes"}
        if action not in valid:
            raise ApplicationError(
                f"{action} does not apply in {state.value}", state.value, type="invalid_state"
            )
        if action == "resume":
            resume_after = (self._view.pause or {}).get("resume_after")
            if resume_after and workflow.now() < _parse_time(resume_after):
                # The shared inference limit still holds, and a resume now would only be refused at the next call.
                raise ApplicationError(
                    f"resume waits for the shared inference limit until {resume_after}",
                    resume_after,
                    type="rate_limited",
                )
        if action == "extend_budget":
            tokens = (payload or {}).get("tokens")
            if tokens is not None and (
                isinstance(tokens, bool)
                or not isinstance(tokens, int)
                or not 0 < tokens <= MAX_EXTEND_TOKENS
            ):
                raise ApplicationError(
                    f"extend_budget needs tokens between 1 and {MAX_EXTEND_TOKENS}",
                    type="invalid_payload",
                )
        if action == "answer":
            _check_answers(self._view.gate["questions"], payload)
        if action == "answer_decisions":
            _check_decision_answers(
                self._view.gate["open"], payload, self._view.gate.get("figures", [])
            )
        if action == "reopen_decisions":
            _check_reopen(self._view.gate.get("reopenable", []), payload)
        if action == "approve_spec" and self._view.gate["problems"]:
            raise ApplicationError(
                "the spec's factory block has problems: " + "; ".join(self._view.gate["problems"]),
                type="invalid_payload",
            )
        if state == RunState.AWAITING_INVESTIGATION_APPROVAL:
            size = (payload or {}).get("size")
            if size is not None and size not in SIZES:
                raise ApplicationError(
                    f"{action} takes a size of {', '.join(SIZES)}", type="invalid_payload"
                )
        if action in FEEDBACK_ACTIONS:
            feedback = (payload or {}).get("feedback")
            if (
                not isinstance(feedback, str)
                or not feedback.strip()
                or len(feedback) > MAX_FEEDBACK_CHARS
            ):
                raise ApplicationError(
                    f"{action} needs feedback of 1 to {MAX_FEEDBACK_CHARS} characters",
                    type="invalid_payload",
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
        if workflow.patched("run-record"):
            await self._record_run()
        if inp.secret_handle and workflow.patched("revoke-secret"):
            await self._revoke(inp.secret_handle)
        return self._view

    async def _record_run(self) -> None:
        """Best effort: the run record is for learning, so a runner that cannot store it never changes the run's outcome."""
        view = self._view
        record = {
            "outcome": view.state.value,
            "ticket_id": self._ticket_id,
            "owner": view.owner,
            # The ticket as the run saw it, kept so a past run can be reviewed after the ticket has changed or left the tracker.
            "ticket": view.ticket,
            "pipeline": (view.pipeline or {}).get("id"),
            # A run keeps the template it started with; only a pipeline that shapes has one.
            "spec_template": (view.pipeline or {}).get("spec_template")
            if any(s["type"] == "shape" for s in (view.pipeline or {}).get("steps", ()))
            else None,
            "workspace": self._workspace,
            "target": (self._target or {}).get("id") if isinstance(self._target, dict) else None,
            "steps": [
                {
                    "step": r.step.value,
                    "agent": r.agent or None,
                    "iteration": r.iteration,
                    "status": r.status.value,
                    "attempts": r.attempts,
                    "started_at": r.started_at,
                    "duration_ms": r.duration_ms,
                    "tokens": r.tokens,
                    "cost_usd": r.cost_usd,
                    # A failed row's error, which names the failing preflight checks or the error kind.
                    "last_error": r.last_error,
                    "detail": r.detail,
                    # What the step's tools did, kept here because the trace holds 500 entries and 24 hours.
                    "tool_use": (r.detail or {}).get("tool_use"),
                    # What sent the step round again: a person's typed text, the engine's CI text, or the answers
                    # to a round of questions. None on a row that no loop started.
                    "feedback": r.feedback,
                    "answers": r.answers,
                }
                for r in view.steps
            ],
            "rounds": dict(self._rounds),
            "spec_revisions": self._spec_revisions,
            "investigation_reworks": self._investigation_reworks,
            "decision_answers": self._decision_answers,
            "decision_counts": self._spec_counts,
            "spec_saved": self._spec_saved,
            "spec_from": self._spec_from,
            "auto": self._auto,
            "recommendation_overrides": self._overrides,
            "gate_actions": self._gate_actions,
            "tokens": view.budget.spent_tokens,
            "cost_usd": view.budget.cost_usd,
            "error": view.error,
        }
        try:
            await workflow.execute_activity(
                "record_run",
                args=[view.run_id, record],
                result_type=dict,
                start_to_close_timeout=CANCEL_SYNC_TIMEOUT,
                retry_policy=RetryPolicy(maximum_attempts=2),
            )
        except ActivityError as err:
            # A cancel stops the write a failed run makes in the flow, and the run stores its record again as it ends.
            if not (self._cancelled and isinstance(err.cause, CancelledError)):
                self._warn("run_record", err, "could not store the run record")

    async def _revoke(self, handle: str) -> None:
        """Best effort: an unreachable wrapper leaves the handle to its own expiry, so the run's end is not blocked."""
        try:
            await workflow.execute_activity(
                "revoke_secret",
                args=[handle],
                result_type=bool,
                start_to_close_timeout=CANCEL_SYNC_TIMEOUT,
                retry_policy=RetryPolicy(maximum_attempts=2),
            )
        except ActivityError as err:
            self._warn("secret_revoke", err, "could not revoke the run token handle")

    async def _end_cancelled(self, ticket_id: str) -> None:
        """The run is already CANCELLED. Close the step that was open, and put the ticket back to `ready` once."""
        view = self._view
        view.current_step = None
        for row in view.steps:
            if row.status in (StepStatus.running, StepStatus.retrying, StepStatus.waiting):
                row.status = StepStatus.failed
                row.last_error = "Cancelled"
        try:
            result = await workflow.execute_activity(
                "sync_tracker_status",
                args=[ticket_id, "ready"],
                result_type=dict,
                start_to_close_timeout=CANCEL_SYNC_TIMEOUT,
                retry_policy=RetryPolicy(maximum_attempts=1),
            )
        except ActivityError as err:
            self._warn("tracker_sync", err, "could not put the ticket back to ready")
        else:
            self._note_read_only(result, "tracker_status", "status ready not written")

    async def _execute(self, inp: RunInput) -> RunView:
        view = self._view
        try:
            ticket = await self._step(
                Step.fetch_ticket, lambda: self._call("fetch_ticket", inp.ticket_id)
            )
            view.ticket = {k: ticket.get(k) for k in _SUMMARY_KEYS if ticket.get(k) is not None}
            await self._sync(inp.ticket_id, "running")

            if inp.prepare and workflow.patched("prepare-step"):
                await self._step(
                    Step.prepare,
                    lambda: self._call("prepare", view.run_id, self._target, inp.mirror_max_age_h),
                )

            if inp.baseline and workflow.patched("baseline-step"):
                self._baseline = await self._step(
                    Step.baseline,
                    lambda: self._call(
                        "baseline", view.run_id, self._job_id(Step.baseline), self._target
                    ),
                    check=_baseline_failure,
                )

            if inp.preflight and workflow.patched("preflight-step"):
                await self._step(
                    Step.preflight,
                    lambda: self._call(
                        "preflight",
                        view.run_id,
                        self._job_id(Step.preflight),
                        ticket,
                        self._target,
                        kind="implement",
                    ),
                    check=_preflight_failure,
                )

            if inp.investigate and workflow.patched("investigate-step"):
                await self._investigate(ticket, inp)

            if inp.spec_from and workflow.patched("spec-only"):
                await self._start_from_saved_spec(inp)
            elif inp.shape and workflow.patched("shape-step"):
                await self._shape(ticket, inp)

            if (
                self._spec_only(inp)
                and self._spec_plan is not None
                and workflow.patched("spec-only")
            ):
                return await self._end_spec_only(inp, ticket)

            feedback = None
            if self._spec_plan is not None:
                plan = {"plan_md": self._spec_plan, "confidence": 1.0}
                self._digest = await self._call("get_digest", ticket, self._target)
            while self._spec_plan is None:
                plan = await self._ask(
                    "plan",
                    lambda answers, allow: self._plan(ticket, feedback, answers, allow, inp),
                    feedback=feedback,
                )
                await self._sync(inp.ticket_id, "needs-input")
                action, payload = await self._gate(
                    RunState.AWAITING_PLAN_APPROVAL,
                    Step.approve_plan,
                    {
                        "kind": "plan",
                        "plan_md": plan["plan_md"],
                        "confidence": plan["confidence"],
                        **self._baseline_gate(),
                    },
                )
                await self._sync(inp.ticket_id, "running")
                if action == "approve_plan":
                    break
                feedback = payload["feedback"]

            branch = f"agent/{inp.ticket_id}-{view.run_id[-8:]}"
            mr_format = inp.mr_format
            base = self._digest["default_branch"]
            feedback = None
            round_no = 0
            while True:
                impl = await self._ask(
                    "implement",
                    lambda answers, allow: self._call(
                        "implement",
                        view.run_id,
                        self._job_id(),
                        ticket,
                        plan["plan_md"],
                        feedback,
                        base,
                        branch,
                        self._remaining("implement"),
                        answers,
                        allow,
                        inp.secret_handle,
                        inp.claude_model,
                        self._target,
                        inp.claude_effort,
                        kind="implement",
                    ),
                    feedback=feedback,
                    check=_implement_failure,
                )
                mr = await self._step(
                    Step.open_mr,
                    lambda: self._call(
                        "open_mr",
                        inp.ticket_id,
                        branch,
                        mr_text.mr_title(ticket, mr_format, plan["plan_md"]),
                        mr_text.mr_body(
                            ticket, plan["plan_md"], impl["summary"], impl["usage"], mr_format
                        ),
                        self._target,
                    ),
                )
                if round_no:
                    await self._comment_mr(mr["id"], round_no, feedback, impl)
                view.mr = {
                    "id": mr["id"],
                    "url": mr["url"],
                    "branch": branch,
                    "commits": impl["commit_count"],
                }
                if inp.ci_wait_s > 0:
                    impl = await self._watch_ci(inp, ticket, plan, base, branch, mr, impl)
                    view.mr["commits"] = impl["commit_count"]
                await self._sync(inp.ticket_id, "in-review")
                action, payload = await self._gate(
                    RunState.AWAITING_MR_REVIEW,
                    Step.review_mr,
                    {
                        "kind": "mr",
                        "mr_url": mr["url"],
                        "summary": impl["summary"],
                        "files_changed": impl["files_changed"],
                        "commits": impl["commit_count"],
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
        view.pause_requested = False
        view.current_step = None
        view.result = {"mr_url": mr["url"], "comment_id": comment.get("comment_id")}
        return view

    async def _start_from_saved_spec(self, inp: RunInput) -> None:
        """Takes the spec a spec-only run saved on this ticket as this run's approved spec, so shaping and the plan are
        skipped. A run that cannot read the saved spec fails, and does not shape again."""
        checked = await self._step(
            Step.approve_spec,
            lambda: self._call("use_spec", self._view.run_id, inp.spec_from, inp.ticket_id),
            check=lambda r: (
                "the saved spec has problems: " + "; ".join(r["problems"])
                if r["problems"]
                else None
            ),
        )
        self._spec_plan = checked["plan_md"]
        self._spec_from = inp.spec_from

    async def _end_spec_only(self, inp: RunInput, ticket: dict) -> RunView:
        """Saves the approved spec on the ticket and ends the run. The ticket goes back to ready, because nothing was built."""
        view = self._view
        template = (inp.pipeline or {}).get("spec_template") or "decision-cards"
        try:
            self._spec_saved = await self._step(
                Step.comment,
                lambda: self._call(
                    "save_spec", view.run_id, inp.ticket_id, self._spec_version, template
                ),
            )
        except _StepFailed:
            await self._sync(inp.ticket_id, "failed")
            return view
        await self._sync(inp.ticket_id, "ready")
        view.state = RunState.COMPLETED
        view.pause_requested = False
        view.current_step = None
        view.result = {"spec_saved": self._spec_saved, "spec_version": self._spec_version}
        return view

    async def _watch_ci(
        self,
        inp: RunInput,
        ticket: dict,
        plan: dict,
        base: str,
        branch: str,
        mr: dict,
        impl: dict,
    ) -> dict:
        """Waits for the merge request's CI. A failing CI sends the failure back to the harness a bounded number of times.

        Returns the latest implement result. A CI that never finishes, or still fails once the fix attempts are spent,
        fails the step, and Restart then gives it a fresh set of attempts.
        """
        attempts = 0
        spent = False

        async def poll() -> dict:
            nonlocal attempts, spent
            if spent:
                attempts, spent = 0, False
            waited = 0
            while True:
                state = await self._call("get_mr", mr["id"], self._target)
                ci = state.get("ci")
                summary = {
                    "ci": ci or "none",
                    "checks": state.get("checks") or [],
                    "pipeline_url": state.get("pipeline_url"),
                }
                if ci in (None, "passing", "failing"):
                    return summary
                if waited >= inp.ci_wait_s:
                    return {**summary, "ci": "timeout"}
                await workflow.sleep(timedelta(seconds=inp.ci_poll_s))
                waited += inp.ci_poll_s

        def verdict(result: dict) -> str | None:
            nonlocal spent
            if result["ci"] == "timeout":
                return "CI did not finish"
            if result["ci"] == "failing" and attempts >= inp.ci_fix_attempts:
                spent = True
                return f"CI is still failing after {attempts} fix attempts"
            return None

        while True:
            result = await self._step(Step.watch_ci, poll, check=verdict)
            row = next(r for r in reversed(self._view.steps) if r.step == Step.watch_ci)
            if result["ci"] != "failing":
                row.detail = {**result, "fix_attempts": attempts}
                return impl
            attempts += 1
            row.detail = {**result, "fix_attempts": attempts}
            names = ", ".join(c["name"] for c in result["checks"] if c.get("state") == "failing")
            feedback = f"CI failed{f' on {names}' if names else ''}. Fix the failing checks."
            # What the code host said about each failing check, capped so a long log cannot swamp the prompt.
            said = "\n".join(
                f"{c['name']}: {c['summary']}"
                for c in result["checks"]
                if c.get("state") == "failing" and c.get("summary")
            )
            if said:
                feedback += f"\n\n{said[:_CI_SUMMARY_CHARS]}\n"
            if result["pipeline_url"]:
                feedback += f" Pipeline: {result['pipeline_url']}"
            impl = await self._ask(
                "implement",
                lambda answers, allow: self._call(
                    "implement",
                    self._view.run_id,
                    self._job_id(),
                    ticket,
                    plan["plan_md"],
                    feedback,
                    base,
                    branch,
                    self._remaining("implement"),
                    answers,
                    allow,
                    inp.secret_handle,
                    inp.claude_model,
                    self._target,
                    kind="implement",
                ),
                feedback=feedback,
                check=_implement_failure,
            )

    async def _comment_mr(
        self, mr_id: str, round_no: int, feedback: str | None, impl: dict
    ) -> None:
        """Records a rework round on the MR. Best effort: the branch already holds the work."""
        body = mr_text.rework_comment(
            round_no, feedback or "", impl["summary"], impl["commit_count"]
        )
        marker = mr_text.marker(self._view.run_id, f"rework-{round_no}")
        try:
            await self._call("comment_mr", mr_id, body, marker, self._target)
        except ActivityError as err:
            self._stop_if_cancelled(err)
            self._warn("mr_comment", err)

    async def _plan(
        self,
        ticket: dict,
        feedback: str | None,
        answers: list[dict] | None,
        allow_questions: bool,
        inp: RunInput,
    ) -> dict:
        """The repo digest is read once per run, and every re-plan reuses it."""
        if self._digest is None:
            self._digest = await self._call("get_digest", ticket, self._target)
        if inp.secret_handle:
            # With a run token the plan is a read-only Claude Code session, which the runner polls like implement.
            return await self._call(
                "plan_session",
                self._view.run_id,
                self._job_id(Step.plan),
                ticket,
                self._digest,
                feedback,
                answers,
                allow_questions,
                self._remaining("plan"),
                inp.secret_handle,
                inp.claude_model,
                self._target,
                inp.claude_effort,
                kind="implement",
            )
        return await self._call(
            "llm_plan",
            self._view.run_id,
            ticket,
            self._digest,
            feedback,
            answers,
            allow_questions,
            self._remaining("plan"),
            self._job_id(Step.plan),
            kind="llm",
        )

    async def _investigate(self, ticket: dict, inp: RunInput) -> None:
        """A read only session reports findings, and a person approves them or sends them back, up to the rework cap.

        The findings are an artifact of the run: the gate carries a reference to it, never the text."""
        view = self._view
        feedback = None
        while True:
            found = await self._step(
                Step.investigate,
                lambda: self._call(
                    "investigate",
                    view.run_id,
                    self._job_id(Step.investigate),
                    ticket,
                    feedback,
                    self._remaining("plan"),
                    inp.secret_handle,
                    inp.claude_model,
                    self._target,
                    inp.claude_effort,
                    kind="implement",
                ),
                phase="plan",
                feedback=feedback,
            )
            await self._sync(inp.ticket_id, "needs-input")
            action, payload = await self._gate(
                RunState.AWAITING_INVESTIGATION_APPROVAL,
                Step.approve_investigation,
                {
                    "kind": "investigation",
                    "artifact": found["artifact"],
                    "reworks_left": MAX_INVESTIGATION_REWORKS - self._investigation_reworks,
                },
            )
            await self._sync(inp.ticket_id, "running")
            size = payload.get("size")
            if action == "approve_investigation":
                if size:
                    await self._call("record_feedback", view.run_id, "investigation", "", size)
                return
            feedback = payload["feedback"]
            self._investigation_reworks += 1
            await self._call("record_feedback", view.run_id, "investigation", feedback, size)

    def _spec_template_arg(self, inp: RunInput) -> tuple:
        """The template the run's shaping session follows. Patched so a run already in flight replays its old call."""
        template = (inp.pipeline or {}).get("spec_template")
        if not template or not workflow.patched("spec-template"):
            return ()
        # The destination follows the template, so a run that replays without it sends the call it always did.
        if self._spec_only(inp) and workflow.patched("spec-only"):
            return (template, "spec-only")
        return (template,)

    @staticmethod
    def _spec_only(inp: RunInput) -> bool:
        return (inp.pipeline or {}).get("destination") == "spec-only"

    async def _shape(self, ticket: dict, inp: RunInput) -> None:
        """Rounds of decisions for a person, then the spec for approval.

        A round is a read only session that stores the decisions and the spec. Answers are stored by the engine, and
        the next session reads them. After the round cap, or once the spec has been sent back, no new round opens."""
        view = self._view
        rounds, revise, auto_turns = 0, False, 0
        # A person's reopen is asked again past the round cap, as a must-ask decision is.
        reopened = False
        feedback = None
        while True:
            found = await self._step(
                Step.shape,
                lambda: self._call(
                    "shape",
                    view.run_id,
                    self._job_id(Step.shape),
                    ticket,
                    revise,
                    self._remaining("plan"),
                    inp.secret_handle,
                    inp.claude_model,
                    self._target,
                    inp.claude_effort,
                    *self._spec_template_arg(inp),
                    kind="implement",
                ),
                phase="plan",
                feedback=feedback,
            )
            refs = {a["name"]: a for a in found["artifacts"]}
            open_ids = refs["decisions.json"]["head"]["open"]
            spec_head = refs["spec.json"]["head"] if "spec.json" in refs else None
            must_ask_open: list[str] = []
            figure_ids = spec_head.get("figures", []) if spec_head else []
            if spec_head:
                open_ids = spec_head["open"]
                self._spec_counts = spec_head["counts"]
                must_ask_open = [i for i in spec_head["blocking"] if i in open_ids]
                if (
                    inp.auto_spec
                    and not revise
                    and auto_turns < AUTO_TURNS
                    and workflow.patched("auto-spec")
                ):
                    auto_turns += 1
                    review = await self._call("auto_review", view.run_id, auto_turns)
                    self._auto = {
                        "confidence": review.get("confidence"),
                        "threshold": AUTO_THRESHOLD,
                        "turns": auto_turns,
                        "accepted": bool(review.get("accepted")),
                        "handed_off": False,
                    }
                    if review.get("accepted"):
                        checked = await self._call(
                            "check_spec", view.run_id, refs["spec.md"]["version"]
                        )
                        if not checked["problems"]:
                            self._spec_plan = checked["plan_md"]
                            self._spec_version = refs["spec.md"]["version"]
                            return
                    elif review.get("answered"):
                        # The agent answered what it may; the next round folds the answers in and is reviewed again.
                        continue
                if inp.auto_spec and self._auto is not None:
                    self._auto["handed_off"] = True
            artifacts = [
                {k: a[k] for k in ("name", "version", "sha256")} for a in found["artifacts"]
            ]
            await self._sync(inp.ticket_id, "needs-input")
            # A must-ask decision is asked again past the round cap, which bounds the shaper's re-ranking and not
            # a person's answers to what the spec cannot be approved without.
            if (
                open_ids
                and not revise
                and (rounds < MAX_DECISION_ROUNDS or must_ask_open or reopened)
            ):
                _, payload = await self._gate(
                    RunState.AWAITING_DECISIONS,
                    Step.answer_decisions,
                    {
                        "kind": "decisions",
                        "round": rounds + 1,
                        "rounds_left": MAX_DECISION_ROUNDS - rounds,
                        "open": open_ids,
                        "artifacts": artifacts,
                        # Only a spec that has figures names them, so a person's notes can be checked against them.
                        **({"figures": figure_ids} if figure_ids else {}),
                    },
                )
                await self._sync(inp.ticket_id, "running")
                rounds += 1
                reopened = False
                given_answers = payload.get("answers", [])
                self._decision_answers += len(given_answers)
                self._overrides += sum(1 for a in given_answers if not a.get("kept_recommendation"))
                notes = payload.get("figure_notes") or []
                if notes and workflow.patched("figure-notes"):
                    await self._call("record_answers", view.run_id, rounds, given_answers, notes)
                else:
                    await self._call("record_answers", view.run_id, rounds, given_answers)
                continue
            spec_version = refs["spec.md"]["version"]
            checked = await self._call("check_spec", view.run_id, spec_version)
            action, payload = await self._gate(
                RunState.AWAITING_SPEC_APPROVAL,
                Step.approve_spec,
                {
                    "kind": "spec",
                    "open": open_ids,
                    **self._baseline_gate(),
                    "revisions_left": MAX_SPEC_REVISIONS - self._spec_revisions,
                    "reopenable": spec_head.get("reopenable", []) if spec_head else [],
                    "artifacts": artifacts,
                    "problems": checked["problems"],
                    # A check recorded before warnings existed has no such key when its history replays.
                    "warnings": checked.get("warnings", []),
                    "overlaps": checked["overlaps"],
                },
            )
            await self._sync(inp.ticket_id, "running")
            if action == "approve_spec":
                # The approved spec is the plan: the plan step and its gate are skipped.
                self._spec_plan = checked["plan_md"]
                self._spec_version = spec_version
                return
            if action == "reopen_decisions":
                await self._call("record_reopens", view.run_id, payload["decisions"])
                reopened, revise = True, False
                continue
            self._spec_revisions += 1
            revise = True
            feedback = payload["feedback"]
            if checked["problems"]:
                feedback += "\n\nThe spec also has to fix: " + "; ".join(checked["problems"]) + "."
            await self._call("record_feedback", view.run_id, "spec", feedback, None)

    def _job_id(self, step: Step = Step.implement) -> str:
        """The id of the model-backed row being run. A retried attempt reuses it, and the next row gets a new one."""
        return f"{self._view.run_id}-{step.value}-{sum(r.step == step for r in self._view.steps)}"

    async def _ask(
        self,
        phase: str,
        call: Callable[[list[dict] | None, bool], Awaitable[dict]],
        *,
        feedback: str | None = None,
        check: Callable[[dict, bool], str | None] | None = None,
    ) -> dict:
        """Runs a model-backed step, and while it comes back with questions puts them to the person at a gate.

        The answers stay with the phase, so a re-plan or a rework still sees them. Once the rounds are used up
        the call is told not to ask, and a model that asks anyway has its questions turned into a plan.
        """
        step = Step(phase)
        while True:
            allow = self._rounds[phase] < MAX_QUESTION_ROUNDS
            answers = list(self._answers[phase]) or None
            result = await self._step(
                step,
                lambda: call(answers, allow),
                phase=phase,
                feedback=feedback,
                answers=answers,
                check=(lambda r: check(r, allow)) if check else None,
            )
            if result["outcome"] != _ASKS[phase]:
                return result
            questions = _clean_questions(result.get("questions"))
            if not allow or not questions:
                return _forced_plan(result, questions)
            self._rounds[phase] += 1
            await self._sync(self._ticket_id, "needs-input")
            _, payload = await self._gate(
                RunState.AWAITING_ANSWER,
                Step.answer,
                {
                    "kind": "questions",
                    "asked_by": phase,
                    "round": self._rounds[phase],
                    "questions": questions,
                },
            )
            await self._sync(self._ticket_id, "running")
            given = {a["id"]: a["text"].strip() for a in payload["answers"]}
            self._answers[phase] += [
                {"question": q["text"], "answer": given[q["id"]]} for q in questions
            ]

    async def _call(self, activity: str, *args: Any, kind: str = "integration") -> dict:
        timeout, retry = {
            "integration": (INTEGRATION_TIMEOUT, INTEGRATION_RETRY),
            "llm": (LLM_TIMEOUT, LLM_RETRY),
            "implement": (self._harness_timeout, IMPLEMENT_RETRY),
        }[kind]
        try:
            result = await workflow.execute_activity(
                activity,
                args=list(args),
                result_type=dict,
                start_to_close_timeout=timeout,
                retry_policy=retry,
                heartbeat_timeout=IMPLEMENT_HEARTBEAT_TIMEOUT if kind == "implement" else None,
                # A cancel stops waiting for a short call at once and lets it finish upstream with its result discarded.
                # A harness job is different: it runs for minutes on the GPU, so it is asked to stop and kills the process.
                cancellation_type=ActivityCancellationType.TRY_CANCEL
                if kind == "implement"
                else ActivityCancellationType.ABANDON,
            )
        except ActivityError as err:
            if self._cancel_ends_flow:
                self._stop_if_cancelled(err)
            raise
        if self._cancel_ends_flow:
            self._stop_if_cancelled()
        return result

    def _stop_if_cancelled(self, err: ActivityError | None = None) -> None:
        """Ends the flow once the run is cancelled, where an activity it awaited hands back.

        Temporal's activity handle takes the flow's cancellation as a cancel request for the activity and does not pass
        it on, so the flow gets the activity's outcome instead: an ActivityError once the activity is abandoned, or its
        result when it completed in the same workflow task as the cancel. Either one must end the flow, never count as a
        fault or let it go on to the next step.
        """
        if self._cancelled:
            raise asyncio.CancelledError() from err

    async def _sync(self, ticket_id: str, status: str) -> None:
        """Projects the run onto the tracker. A failure is a warning, never a failed run."""
        if status == self._synced:
            return
        try:
            result = await self._call("sync_tracker_status", ticket_id, status)
        except ActivityError as err:
            self._stop_if_cancelled(err)
            self._warn("tracker_sync", err, f"could not set the ticket to {status}")
        else:
            self._synced = status
            self._note_read_only(result, "tracker_status", f"status {status} not written")

    def _note_read_only(self, result: dict, kind: str, what: str) -> bool:
        """A read-only tracker answers a write with the read-only result: not a failure, so the write is recorded as skipped."""
        if result.get("read_only") is not True:
            return False
        # The reason is the same for every skip, so the page says it once and each entry names only the write.
        entry = {"kind": kind, "message": what}
        if result.get("wanted"):
            # What a person should do in the tracker, when the tracker can name it.
            entry["wanted"] = str(result["wanted"])
        self._view.skipped.append(entry)
        return True

    def _warn(self, kind: str, err: ActivityError, prefix: str = "") -> None:
        message = getattr(err.cause, "message", None) or str(err)
        self._view.warnings.append(
            {"kind": kind, "message": f"{prefix}: {message}" if prefix else message}
        )

    def _remaining(self, phase: str) -> int:
        budget = self._view.budget.phases[phase]
        return budget.allowance - budget.spent

    def _new_row(
        self,
        step: Step,
        status: StepStatus,
        feedback: str | None = None,
        answers: list[dict] | None = None,
    ) -> StepRow:
        view = self._view
        row = StepRow(
            step=step,
            iteration=sum(r.step == step for r in view.steps) + 1,
            status=status,
            attempts=1,
            started_at=workflow.now().isoformat(),
            feedback=feedback,
            answers=answers,
            agent=next(
                (
                    s.get("agent") or ""
                    for s in (view.pipeline or {}).get("steps", ())
                    if s.get("type") == step.value
                ),
                "",
            ),
        )
        view.steps.append(row)
        view.current_step = step
        return row

    def _baseline_gate(self) -> dict:
        return {"baseline": self._baseline} if self._baseline is not None else {}

    async def _gate(self, state: RunState, step: Step, gate: dict) -> tuple[str, dict]:
        """Waits, with no timeout, for the human decision that `act` records."""
        view = self._view
        started = workflow.now()
        row = self._new_row(step, StepStatus.waiting)
        self._decision = None
        view.pause_requested = False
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
        answers: list[dict] | None = None,
        check: Callable[[dict], str | None] | None = None,
    ) -> dict:
        """Runs one step as a row. `check` turns a result that is a failure, not a fault, into a message.

        A model-backed step that is stopped by its budget or the shared inference limit does not fail the run.
        Its row is closed, the run waits for a person, and the step is run again as a new row.
        """
        view = self._view
        while True:
            if self._guardrails:
                await self._pause_point()
                if phase is not None and self._remaining(phase) < self._min_llm_tokens:
                    await self._budget_gate(phase)
                    continue
            started = workflow.now()
            row = self._new_row(step, StepStatus.running, feedback, answers)
            if step in (Step.implement, Step.investigate, Step.shape) or (
                step == Step.plan and self._plan_session
            ):
                # Known before the job starts, so the run page can follow the trace of a job that is still running.
                row.detail = {"job_id": self._job_id(step)}
            failure = None
            stop = None
            try:
                result = await body()
            except ActivityError as err:
                self._stop_if_cancelled(err)
                if self._guardrails and (until := _rate_limited_until(err)):
                    stop = ("rate_limit", until)
                else:
                    failure = getattr(err.cause, "message", None) or str(err)
                    self._note_attempts(row, err)
                    self._note_attempt_usage(
                        row,
                        _failed_attempts(err),
                        returned=getattr(err.cause, "type", None) != "JobLost",
                    )
                    if phase is not None and (spent := _failed_usage(err)):
                        self._spend(phase, spent, row)
            else:
                row.duration_ms = int((workflow.now() - started).total_seconds() * 1000)
                self._note_workspace(row, result)
                self._note_attempt_usage(row, result.get("attempts_usage"), returned=True)
                if phase is not None:
                    self._spend(phase, result, row)
                if self._guardrails and (reason := _stop_reason(result)):
                    stop = (reason, result.get("blocked_until"))
                else:
                    failure = check(result) if check else None
            if stop is not None:
                reason, until = stop
                row.status = StepStatus.failed
                row.last_error = (
                    "Stopped: budget exhausted"
                    if reason == "budget"
                    else "Stopped by the shared inference limit"
                )
                if reason == "budget":
                    await self._budget_gate(phase or step.value)
                else:
                    await self._rate_pause(until)
                continue
            if failure is not None:
                row.status = StepStatus.failed
                row.last_error = failure
                view.state = RunState.FAILED
                view.error = {"step": step.value, "message": failure}
                if not self._restartable:
                    raise _StepFailed()
                await self._wait_for_restart()
                continue
            # Only the comment step is a tracker write, and the ticket the fetch step reads carries `read_only` too.
            if step == Step.comment and self._note_read_only(
                result, "tracker_comment", "comment not written"
            ):
                row.status = StepStatus.skipped
                row.detail = {"skipped": result.get("message")}
            else:
                row.status = StepStatus.done
            return result

    async def _wait_for_restart(self) -> None:
        """The run stays FAILED until the person restarts it. The failed step is then run again as a new row,
        and the steps that are done keep their outputs."""
        view = self._view
        self._decision = None
        view.pause_requested = False
        await self._sync(self._ticket_id, "failed")
        if workflow.patched("run-record"):
            await self._record_run()
            if self._cancel_ends_flow:
                self._stop_if_cancelled()
        await workflow.wait_condition(lambda: self._decision is not None)
        view.error = None
        await self._sync(self._ticket_id, "running")

    @staticmethod
    def _note_attempts(row: StepRow, err: ActivityError) -> None:
        """A call that ran out of attempts shows the attempts it used, not the one the row started with."""
        if err.retry_state == RetryState.MAXIMUM_ATTEMPTS_REACHED:
            policy = {
                "llm_plan": LLM_RETRY,
                "implement": IMPLEMENT_RETRY,
                "plan_session": IMPLEMENT_RETRY,
                "investigate": IMPLEMENT_RETRY,
                "shape": IMPLEMENT_RETRY,
            }.get(err.activity_type, INTEGRATION_RETRY)
            row.attempts = policy.maximum_attempts

    @staticmethod
    def _note_attempt_usage(
        row: StepRow, attempts: list[dict] | None, returned: bool = False
    ) -> None:
        """Keeps each lost attempt's tokens and error on the row. An attempt that returned is one more than those that were lost,
        so a row that succeeded on a retry counts it, which `attempts` alone cannot show."""
        if not attempts:
            return
        row.detail = {**(row.detail or {}), "attempts_usage": attempts}
        if returned:
            row.attempts = max(row.attempts, len(attempts) + 1)

    async def _pause_point(self) -> None:
        """Where a pause asked for while a step ran takes effect."""
        view = self._view
        if not view.pause_requested:
            return
        view.pause_requested = False
        view.pause = {"reason": "user"}
        await self._paused()

    async def _rate_pause(self, until: str | None) -> None:
        """The shared inference limit stopped this run. Resume is refused until the limit has had time to clear."""
        self._view.pause = {
            "reason": "rate_limit",
            "resume_after": until or workflow.now().isoformat(),
        }
        await self._paused()

    async def _paused(self) -> None:
        self._resumed = False
        self._view.pause_requested = False
        self._view.state = RunState.PAUSED
        await workflow.wait_condition(lambda: self._resumed)

    async def _budget_gate(self, phase: str) -> None:
        """Waits for the person to extend the phase's allowance. Nothing finished is redone: the step that ran
        out is run again as a new row, from what it already pushed."""
        view = self._view
        budget = view.budget.phases[phase]
        self._decision = None
        view.pause_requested = False
        view.state = RunState.BUDGET_EXCEEDED
        view.gate = {
            "kind": "budget",
            "phase": phase,
            "spent": budget.spent,
            "allowance": budget.allowance,
            "default_extend_tokens": self._default_extend_tokens(phase),
        }
        await workflow.wait_condition(lambda: self._decision is not None)
        _, payload = self._decision
        tokens = payload.get("tokens") or self._default_extend_tokens(phase)
        budget.allowance += tokens
        view.budget.total_tokens += tokens

    def _default_extend_tokens(self, phase: str) -> int:
        return default_extend_tokens(
            self._view.budget.preset, phase, before_plan_sessions=self._before_plan_sessions
        )

    def _note_workspace(self, row: StepRow, result: dict) -> None:
        """The first job's build is the run's. A later job that ran in another build keeps it on its own row, which
        happens when a gate waits past the harness's pin and the next job gets a fresh build."""
        build = result.get("workspace") if isinstance(result, dict) else None
        if not build:
            return
        if self._workspace is None:
            self._workspace = build
        elif (build.get("layer"), build.get("commit")) != (
            self._workspace.get("layer"),
            self._workspace.get("commit"),
        ):
            row.detail = {**(row.detail or {}), "workspace": build}

    def _spend(self, phase: str, result: dict, row: StepRow) -> None:
        usage = result["usage"]
        input_tokens, output_tokens = usage.get("input_tokens", 0), usage.get("output_tokens", 0)
        cache_read, cache_creation = (
            usage.get("cache_read_tokens", 0),
            usage.get("cache_creation_tokens", 0),
        )
        budget = self._view.budget
        tokens = counted_tokens(budget, usage)
        cost = cost_usd(
            input_tokens,
            output_tokens,
            usage.get("model"),
            cache_read,
            cache_creation,
            usage.get("requests") or 0,
        )
        budget.phases[phase].spent += tokens
        budget.spent_tokens += tokens
        budget.cost_usd = round(budget.cost_usd + cost, 6)
        row.tokens += tokens
        row.cost_usd = round(row.cost_usd + cost, 6)
        row.detail = {
            **(row.detail or {}),
            "model": usage.get("model"),
            **({"effort": usage["effort"]} if usage.get("effort") else {}),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            **(
                {"cache_read_tokens": cache_read, "cache_creation_tokens": cache_creation}
                if cache_read or cache_creation
                else {}
            ),
            # A harness job also says how many model turns and tool calls it made and what its tools did, a plan call has none.
            **{k: result[k] for k in ("turns", "tool_calls", "tool_use") if k in result},
        }


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _rate_limited_until(err: ActivityError) -> str | None:
    """When the shared inference limit lifts, if that is what stopped the call."""
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.type == "LlmRateLimited":
        return cause.details[0] if cause.details else None
    return None


def _failed_usage(err: ActivityError) -> dict | None:
    """The usage a failed session carried in its error details, None for a failure that used no model."""
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.details:
        first = cause.details[0]
        if isinstance(first, dict) and isinstance(first.get("usage"), dict):
            return first
    return None


def _failed_attempts(err: ActivityError) -> list[dict] | None:
    """The lost attempts a failed call carried in its error details."""
    cause = err.cause
    if isinstance(cause, ApplicationError) and cause.details:
        first = cause.details[0]
        if isinstance(first, dict) and isinstance(first.get("attempts_usage"), list):
            return first["attempts_usage"]
    return None


def _stop_reason(result: dict) -> str | None:
    """`budget` or `rate_limit` when a model-backed call stopped short for that reason and the run may carry on."""
    if result.get("outcome") == "budget":
        return "budget"
    if result.get("outcome") == "interrupted":
        reason = (result.get("failure") or {}).get("reason")
        return reason if reason in ("budget", "rate_limit") else None
    return None


def _check_answers(questions: list[dict], payload: dict | None) -> None:
    """Every question answered once, each answer 1 to MAX_ANSWER_CHARS characters, and no unknown id."""
    answers = (payload or {}).get("answers")
    invalid = ApplicationError(
        f"answer needs one answer of 1 to {MAX_ANSWER_CHARS} characters for each question",
        type="invalid_payload",
    )
    if not isinstance(answers, list) or not all(
        isinstance(a, dict) and isinstance(a.get("id"), str) and isinstance(a.get("text"), str)
        for a in answers
    ):
        raise invalid
    if sorted(a["id"] for a in answers) != sorted(q["id"] for q in questions):
        raise invalid
    if any(not a["text"].strip() or len(a["text"]) > MAX_ANSWER_CHARS for a in answers):
        raise invalid


def _check_reopen(reopenable: list[str], payload: dict | None) -> None:
    """The decisions to ask again: each one once, and each one the spec holds closed as a person's or the agent's call."""
    ids = (payload or {}).get("decisions")
    if (
        not isinstance(ids, list)
        or not ids
        or len(set(ids)) != len(ids)
        or any(i not in reopenable for i in ids)
    ):
        raise ApplicationError(
            "reopen_decisions needs the ids of closed ask or agent decisions of the spec, each once",
            type="invalid_payload",
        )


def _check_decision_answers(
    open_ids: list[str], payload: dict | None, figure_ids: list[str] | None = None
) -> None:
    """One entry per decision answered: an option id or free text. A decision left out keeps the recommendation as a
    proposal and stays open. A round may instead carry only notes on figures, each figure once, and the shaper redraws them."""
    invalid = ApplicationError(
        "answer_decisions needs answers of an option id or text for the open decisions",
        type="invalid_payload",
    )
    notes = (payload or {}).get("figure_notes")
    if notes is not None:
        if (
            not isinstance(notes, list)
            or len({n.get("figure_id") for n in notes if isinstance(n, dict)}) != len(notes)
            or not all(
                isinstance(n, dict)
                and n.get("figure_id") in (figure_ids or [])
                and isinstance(n.get("text"), str)
                and 0 < len(n["text"].strip())
                and len(n["text"]) <= MAX_ANSWER_CHARS
                for n in notes
            )
        ):
            raise ApplicationError(
                "figure_notes needs one note of 1 to "
                f"{MAX_ANSWER_CHARS} characters for each figure of the spec",
                type="invalid_payload",
            )
    answers = (payload or {}).get("answers", [] if notes else None)
    if not isinstance(answers, list) or (not answers and not notes):
        raise invalid
    seen = set()
    for a in answers:
        if (
            not isinstance(a, dict)
            or a.get("decision_id") not in open_ids
            or a["decision_id"] in seen
        ):
            raise invalid
        seen.add(a["decision_id"])
        option, text = a.get("option_id"), a.get("text")
        if not (isinstance(option, str) and option.strip()) and not (
            isinstance(text, str) and text.strip()
        ):
            raise invalid
        if isinstance(text, str) and len(text) > MAX_ANSWER_CHARS:
            raise invalid


def _clean_questions(raw: Any) -> list[dict]:
    """Questions from a model or a harness, as `{id, text}` with ids this workflow assigns and the limits applied."""
    texts = (
        [q.get("text") if isinstance(q, dict) else q for q in raw if q]
        if isinstance(raw, list)
        else []
    )
    texts = [t.strip()[:MAX_QUESTION_CHARS] for t in texts if isinstance(t, str) and t.strip()]
    return [{"id": f"q{i}", "text": t} for i, t in enumerate(texts[:MAX_QUESTIONS], 1)]


def _forced_plan(result: dict, questions: list[dict]) -> dict:
    """A plan from a model that asked after it was told not to, so a stubborn model cannot stall the run.

    The questions stay visible as open assumptions and the confidence is low, so the plan gate flags it.
    """
    listed = "\n".join(f"- {q['text']}" for q in questions) or "- (none listed)"
    plan_md = (
        "## Plan\nThe model kept asking questions after the question limit and gave no plan. "
        f"These stayed open, and the work would have to assume an answer to each:\n{listed}"
    )
    return {**result, "outcome": "plan", "plan_md": plan_md, "confidence": 0.2}


def _baseline_failure(result: dict) -> str | None:
    """A red or unfinished base is shown at the gate and does not fail the run, unless the target requires a green base."""
    if not result.get("require_green"):
        return None
    if result["status"] in ("none", "unavailable"):
        return f"the target requires a green base and there is no baseline: {result.get('reason', '')}".strip()
    if result["status"] == "incomplete" or result["red"]:
        return f"the target requires a green base, and {result['red']} of {result['total']} checks are red or unfinished on it"
    return None


def _preflight_failure(result: dict) -> str | None:
    if result["outcome"] == "done":
        return None
    return (result.get("failure") or {}).get("message") or "the preflight failed without a reason"


def _implement_failure(result: dict, allow_questions: bool) -> str | None:
    if result["outcome"] == "done":
        return None
    if result["outcome"] == "needs_input":
        if not allow_questions:
            return "the agent asked for input after the question limit"
        return (
            None
            if _clean_questions(result.get("questions"))
            else "the agent asked for input without a question"
        )
    if result["outcome"] == "interrupted":
        return f"agent runner outcome {result['outcome']} is not supported in this build"
    return (result.get("failure") or {}).get("message") or "the agent failed without a reason"
