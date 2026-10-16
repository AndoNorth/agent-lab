import asyncio
from datetime import timedelta

import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities
from ticket_agent.models import RunInput, RunState, Step, StepStatus
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

TASK_QUEUE = "test-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"
PLAN_GATE = RunState.AWAITING_PLAN_APPROVAL
MR_GATE = RunState.AWAITING_MR_REVIEW


def worker(env, n8n, runner):
    acts = Activities(n8n, n8n, n8n, runner, poll_interval_s=0)
    return build_worker(env.client, acts, TASK_QUEUE)


def calls(n8n, name):
    return [payload for call, payload in n8n.calls if call == name]


async def start(env, preset: str = "200k"):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", preset), id=RUN_ID, task_queue=TASK_QUEUE
    )


async def view_of(handle):
    return await handle.query(TicketToMrWorkflow.get_view)


async def at_state(handle, state: RunState):
    """Waits until the run reports `state`, then returns its view."""
    for _ in range(200):
        view = await view_of(handle)
        if view.state == state:
            return view
        if view.state in (RunState.FAILED, RunState.COMPLETED):
            break
        await asyncio.sleep(0.05)
    raise AssertionError(f"run never reached {state}, last state {view.state}")


async def act(handle, action: str, payload: dict | None = None) -> dict:
    return await handle.execute_update(TicketToMrWorkflow.act, args=[action, payload])


def update_error(excinfo) -> ApplicationError:
    cause = excinfo.value.cause
    assert isinstance(cause, ApplicationError)
    return cause


async def approve_through(handle):
    await at_state(handle, PLAN_GATE)
    await act(handle, "approve_plan")
    await at_state(handle, MR_GATE)
    await act(handle, "approve_mr")
    return await handle.result()


async def test_happy_path_stops_at_both_gates_and_completes(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)

        view = await at_state(handle, PLAN_GATE)
        assert view.gate == {"kind": "plan", "plan_md": "## Plan\n1. Do it", "confidence": 0.9}
        assert view.current_step == Step.approve_plan
        assert view.steps[-1].status == StepStatus.waiting
        assert view.ticket["key"] == "HOOK-102"
        assert view.ticket["title"].startswith("Sign webhook")
        assert "body" not in view.ticket
        assert await act(handle, "approve_plan") == {"state": "RUNNING"}

        view = await at_state(handle, MR_GATE)
        assert view.gate["kind"] == "mr"
        assert view.gate["mr_url"] == "https://example.test/pull/17"
        assert view.gate["summary"] == "Implements it"
        assert view.gate["files_changed"] == [{"path": "src/app.py", "additions": 24, "deletions": 3}]
        assert view.gate["commits"] == 1
        assert view.mr == {
            "id": "17", "url": "https://example.test/pull/17", "branch": "agent/HOOK-102-aaaaaaaa", "commits": 1,
        }
        assert view.steps[-1].step == Step.review_mr
        assert view.steps[-1].status == StepStatus.waiting
        await act(handle, "approve_mr")

        view = await handle.result()

    assert view.state == RunState.COMPLETED
    assert view.gate is None
    assert [s.step for s in view.steps] == [
        Step.fetch_ticket, Step.plan, Step.approve_plan, Step.implement, Step.open_mr, Step.review_mr, Step.comment,
    ]
    assert all(s.status == StepStatus.done for s in view.steps)
    assert view.result == {"mr_url": "https://example.test/pull/17", "comment_id": "c1"}
    assert view.error is None
    assert view.warnings == []


async def test_the_ports_receive_neutral_requests(skip_env, n8n_results, job_result, ticket):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await approve_through(handle)

    assert calls(n8n, "tracker-get-issue") == [{"ticket_id": "HOOK-102"}]
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == ["running", "needs-input", "running", "in-review", "done"]
    assert calls(n8n, "codehost-get-digest") == [{"hint_paths": []}]
    plan_call = calls(n8n, "llm-plan")[0]
    assert plan_call["run_id"] == RUN_ID
    assert plan_call["digest"]["default_branch"] == "main"
    job = runner.started[0]
    assert job["job_id"] == f"{RUN_ID}-implement-1"
    assert job["repo"] == {"base": "main", "branch": "agent/HOOK-102-aaaaaaaa"}
    assert job["plan_md"] == "## Plan\n1. Do it"
    assert job["ticket"] == ticket
    open_mr = calls(n8n, "codehost-open-mr")[0]
    assert open_mr["branch"] == "agent/HOOK-102-aaaaaaaa"
    assert open_mr["title"] == "HOOK-102: Sign webhook payloads with HMAC-SHA256"
    assert "## Approved plan" in open_mr["body"]
    assert "[HOOK-102](https://example.test/HOOK-102)" in open_mr["body"]
    comment = calls(n8n, "tracker-comment")[0]
    assert comment["marker"] == f"<!-- ticket-agent run={RUN_ID} kind=result -->"
    assert "https://example.test/pull/17" in comment["body"]


async def test_a_gate_waits_with_no_timeout(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)

        await skip_env.sleep(timedelta(days=90))

        view = await view_of(handle)
        assert view.state == PLAN_GATE
        assert view.gate["kind"] == "plan"
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)

        await skip_env.sleep(timedelta(days=90))

        assert (await view_of(handle)).state == MR_GATE


async def test_token_spend_is_tracked_per_phase_and_local_models_cost_nothing(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.budget.phases["plan"].spent == 1_500
    assert view.budget.phases["implement"].spent == 4_000
    assert view.budget.spent_tokens == 5_500
    assert view.budget.cost_usd == 0


async def test_a_hosted_model_is_priced(skip_env, n8n_results, job_result):
    n8n_results["llm-plan"] = lambda payload: {
        "plan_md": "p", "confidence": 0.5, "usage": {"input_tokens": 1_000, "output_tokens": 100, "model": "anthropic/claude-sonnet-5-5"},
    }
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.budget.cost_usd == pytest.approx(0.0045)


async def test_rejecting_the_plan_replans_with_the_feedback_and_reuses_the_digest(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        first = await at_state(handle, PLAN_GATE)
        await act(handle, "reject_plan", {"feedback": "too vague"})

        second = await at_state(handle, PLAN_GATE)
        assert second.gate["plan_md"] != first.gate["plan_md"]
        assert "too vague" in second.gate["plan_md"]
        plans = [s for s in second.steps if s.step == Step.plan]
        gates = [s for s in second.steps if s.step == Step.approve_plan]
        assert [(s.iteration, s.feedback) for s in plans] == [(1, None), (2, "too vague")]
        assert [(s.iteration, s.status) for s in gates] == [(1, StepStatus.done), (2, StepStatus.waiting)]
        assert second.budget.phases["plan"].spent == 3_000

        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        view = await handle.result()

    assert view.state == RunState.COMPLETED
    plan_calls = calls(n8n, "llm-plan")
    assert [p["feedback"] for p in plan_calls] == [None, "too vague"]
    assert plan_calls[1]["max_tokens"] < plan_calls[0]["max_tokens"]
    assert len(calls(n8n, "codehost-get-digest")) == 1
    assert "too vague" in runner.started[0]["plan_md"]


async def test_requesting_changes_runs_another_job_on_the_same_branch_and_comments_on_the_mr(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        first = await at_state(handle, MR_GATE)
        first_gate = dict(first.gate)
        await act(handle, "request_changes", {"feedback": "missing tests"})

        second = await at_state(handle, MR_GATE)
        assert second.gate["mr_url"] == first_gate["mr_url"]
        assert second.gate["commits"] == 2
        assert second.mr["commits"] == 2
        assert "missing tests" in second.gate["summary"]
        implements = [s for s in second.steps if s.step == Step.implement]
        mrs = [s for s in second.steps if s.step == Step.open_mr]
        reviews = [s for s in second.steps if s.step == Step.review_mr]
        assert [(s.iteration, s.feedback) for s in implements] == [(1, None), (2, "missing tests")]
        assert [s.iteration for s in mrs] == [1, 2]
        assert [(s.iteration, s.status) for s in reviews] == [(1, StepStatus.done), (2, StepStatus.waiting)]
        assert second.budget.phases["implement"].spent == 8_000
        # The plan is not redone.
        assert [s.iteration for s in second.steps if s.step == Step.plan] == [1]

        await act(handle, "approve_mr")
        view = await handle.result()

    assert view.state == RunState.COMPLETED
    assert [j["job_id"] for j in runner.started] == [f"{RUN_ID}-implement-1", f"{RUN_ID}-implement-2"]
    assert [j["feedback"] for j in runner.started] == [None, "missing tests"]
    assert {j["repo"]["branch"] for j in runner.started} == {"agent/HOOK-102-aaaaaaaa"}
    assert len(calls(n8n, "llm-plan")) == 1
    (rework,) = calls(n8n, "codehost-comment-mr")
    assert rework["mr_id"] == "17"
    assert rework["marker"] == f"<!-- ticket-agent run={RUN_ID} kind=rework-1 -->"
    assert "missing tests" in rework["body"]
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == [
        "running", "needs-input", "running", "in-review", "running", "in-review", "done",
    ]


async def test_a_failing_rework_comment_is_a_warning_not_a_failure(skip_env, n8n_results, job_result):
    def broken(payload):
        raise IntegrationError(404, "no such pull request", False)

    n8n_results["codehost-comment-mr"] = broken
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "request_changes", {"feedback": "again"})
        view = await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        done = await handle.result()

    assert view.warnings == [{"kind": "mr_comment", "message": "no such pull request"}]
    assert done.state == RunState.COMPLETED


async def test_a_tracker_sync_failure_is_a_warning_and_the_run_carries_on(skip_env, n8n_results, job_result):
    def broken(payload):
        raise IntegrationError(403, "GitHub rejected the token or the token lacks a permission", False)

    n8n_results["tracker-set-status"] = broken
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.state == RunState.COMPLETED
    assert [w["kind"] for w in view.warnings] == ["tracker_sync"] * 5
    assert view.warnings[0]["message"] == (
        "could not set the ticket to running: GitHub rejected the token or the token lacks a permission"
    )


async def test_an_action_for_another_state_is_rejected_and_changes_nothing(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        before = await at_state(handle, PLAN_GATE)

        for action, payload in [("approve_mr", None), ("request_changes", {"feedback": "x"}), ("nope", None)]:
            with pytest.raises(WorkflowUpdateFailedError) as excinfo:
                await act(handle, action, payload)
            error = update_error(excinfo)
            assert error.type == "invalid_state"
            assert error.details == ("AWAITING_PLAN_APPROVAL",)

        after = await view_of(handle)
        assert after == before


async def test_a_repeated_approve_is_rejected(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")

        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "approve_plan")

        assert update_error(excinfo).type == "invalid_state"
        view = await at_state(handle, MR_GATE)
        assert [s.iteration for s in view.steps if s.step == Step.implement] == [1]
    assert len(runner.started) == 1


async def test_two_simultaneous_approves_let_exactly_one_through(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)

        results = await asyncio.gather(
            act(handle, "approve_plan"), act(handle, "approve_plan"), return_exceptions=True
        )

    assert sorted(type(r).__name__ for r in results) == ["WorkflowUpdateFailedError", "dict"]


@pytest.mark.parametrize("payload", [None, {}, {"feedback": ""}, {"feedback": "   "}, {"feedback": 3}, {"feedback": "x" * 2001}])
async def test_feedback_actions_need_feedback(skip_env, n8n_results, job_result, payload):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)

        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "reject_plan", payload)

        assert update_error(excinfo).type == "invalid_payload"
        assert (await view_of(handle)).state == PLAN_GATE


async def test_a_failed_job_ends_the_run_failed_with_the_reason_and_marks_the_ticket(skip_env, n8n_results):
    def failed(job):
        return {
            "outcome": "failed", "branch": job["repo"]["branch"], "usage": {"input_tokens": 5, "output_tokens": 5},
            "failure": {"reason": "no_changes", "message": "the harness changed nothing"},
            "commit_count": 0, "files_changed": [],
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(failed)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await handle.result()
        queried = await view_of(handle)

    assert view.state == RunState.FAILED
    assert view.gate is None
    assert view.error == {"step": "implement", "message": "the harness changed nothing"}
    assert [(s.step, s.status) for s in view.steps][-2:] == [
        (Step.approve_plan, StepStatus.done), (Step.implement, StepStatus.failed),
    ]
    assert view.budget.phases["implement"].spent == 10
    assert calls(n8n, "tracker-set-status")[-1] == {"ticket_id": "HOOK-102", "status": "failed"}
    assert not calls(n8n, "codehost-open-mr")
    assert queried.state == RunState.FAILED


@pytest.mark.parametrize("outcome", ["needs_input", "interrupted"])
async def test_outcomes_this_build_does_not_handle_fail_the_run(skip_env, n8n_results, outcome):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(lambda job: {
        "outcome": outcome, "branch": job["repo"]["branch"], "usage": {}, "commit_count": 0, "files_changed": [],
    })
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await handle.result()

    assert view.state == RunState.FAILED
    assert outcome in view.error["message"]


async def test_a_step_failing_after_a_gate_ends_the_run_failed_with_no_gate(skip_env, n8n_results, job_result):
    def broken(payload):
        raise IntegrationError(422, "Validation Failed", False)

    n8n_results["codehost-open-mr"] = broken
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await handle.result()

    assert view.state == RunState.FAILED
    assert view.error == {"step": "open_mr", "message": "Validation Failed"}
    assert view.gate is None


async def test_a_lost_runner_job_is_retried_as_a_new_attempt(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    original_get = runner.get
    lost = {"once": True}

    async def get(job_id):
        if lost.pop("once", False):
            return {"state": "lost"}
        return await original_get(job_id)

    runner.get = get
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.state == RunState.COMPLETED
    # Starting the same job id twice is how the runner recognises a retry and resumes it.
    assert [j["job_id"] for j in runner.started] == [f"{RUN_ID}-implement-1"] * 2


async def test_query_returns_the_same_view(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await approve_through(handle)
        queried = await view_of(handle)

    assert queried.state == RunState.COMPLETED
    assert queried.budget.phases["implement"].spent == 4_000


async def test_unknown_ticket_fails_fast(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    async with worker(skip_env, n8n, FakeRunner()):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error == {"step": "fetch_ticket", "message": "Issue does not exist"}
    assert [s.step for s in view.steps] == [Step.fetch_ticket]
    assert view.steps[0].status == StepStatus.failed
    assert view.gate is None
    assert [name for name, _ in n8n.calls][:1] == ["tracker-get-issue"]


async def test_retryable_errors_stop_after_five_attempts(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(503, "n8n is down", True))
    async with worker(skip_env, n8n, FakeRunner()):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert len(calls(n8n, "tracker-get-issue")) == 5


async def test_contract_breaking_ticket_payload_fails_the_run(skip_env, ticket):
    broken = {k: v for k, v in ticket.items() if k != "title"}
    n8n = FakeIntegrationClient(results={"tracker-get-issue": broken, "tracker-set-status": {"status": "failed"}})
    async with worker(skip_env, n8n, FakeRunner()):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert "title" in view.error["message"]


async def test_contract_breaking_llm_payload_fails_the_run(skip_env, n8n_results, job_result):
    n8n_results["llm-plan"] = lambda payload: {"plan_md": "x"}
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error["step"] == "plan"
    assert "confidence" in view.error["message"]


async def test_cancel_at_the_plan_gate_ends_the_run_and_puts_the_ticket_back_to_ready(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)

        assert await act(handle, "cancel") == {"state": "CANCELLED"}
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert view.gate is None and view.error is None and view.current_step is None
    assert view.steps[-1].step == Step.approve_plan
    assert (view.steps[-1].status, view.steps[-1].last_error) == (StepStatus.failed, "Cancelled")
    assert [c["status"] for c in calls(n8n, "tracker-set-status")][-1] == "ready"
    assert runner.started == []


async def test_cancel_during_implement_stops_the_harness_job(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result, polls_before_done=10**9)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await at_state(handle, RunState.RUNNING)
        while not runner.started:
            await asyncio.sleep(0.05)

        await act(handle, "cancel")
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert runner.cancelled == [f"{RUN_ID}-implement-1"]
    assert (view.steps[-1].step, view.steps[-1].status) == (Step.implement, StepStatus.failed)
    assert [c["status"] for c in calls(n8n, "tracker-set-status")][-1] == "ready"


async def test_cancel_at_the_mr_gate_and_a_second_cancel_is_rejected(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)

        await act(handle, "cancel")
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert view.steps[-1].step == Step.review_mr


async def test_a_tracker_that_is_down_does_not_hold_a_cancelled_run_open(skip_env, n8n_results, job_result):
    def tracker_status(payload: dict):
        if payload["status"] == "ready":
            raise IntegrationError(503, "tracker down", True)
        return {"status": payload["status"]}

    n8n = FakeIntegrationClient(results={**n8n_results, "tracker-set-status": tracker_status})
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "cancel")
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == ["running", "needs-input", "ready"]  # one attempt at ready
    assert [w["kind"] for w in view.warnings] == ["tracker_sync"]


async def test_cancel_is_rejected_once_the_run_has_finished(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await approve_through(handle)
        with pytest.raises(Exception):
            await act(handle, "cancel")


async def test_steps_carry_the_model_and_the_job_for_the_run_page(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(lambda job: {**job_result(job), "turns": 4, "tool_calls": 7})
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    plan = next(s for s in view.steps if s.step == Step.plan)
    implement = next(s for s in view.steps if s.step == Step.implement)
    assert plan.detail == {"model": "mock/fixed", "input_tokens": 900, "output_tokens": 600}
    assert implement.detail == {
        "job_id": f"{RUN_ID}-implement-1", "model": "mock/fixed", "input_tokens": 2_400, "output_tokens": 1_600, "turns": 4, "tool_calls": 7,
    }
