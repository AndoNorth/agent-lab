import asyncio

import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities
from ticket_agent.models import RunInput, RunState, Step, StepStatus
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

QUEUE = "restart-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"


def worker(env, n8n, runner) -> Worker:
    return build_worker(env.client, Activities(n8n, n8n, n8n, runner, poll_interval_s=0), QUEUE)


async def start(env, preset: str = "200k"):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", preset), id=RUN_ID, task_queue=QUEUE
    )


async def view_of(handle):
    return await handle.query(TicketToMrWorkflow.get_view)


async def at_state(handle, *states: RunState):
    view = None
    for _ in range(300):
        view = await view_of(handle)
        if view.state in states:
            return view
        await asyncio.sleep(0.05)
    raise AssertionError(f"run never reached {states}, last state {view.state}")


async def act(handle, action: str, payload: dict | None = None) -> dict:
    return await handle.execute_update(TicketToMrWorkflow.act, args=[action, payload])


async def drive_to_completion(handle) -> None:
    """Approves both gates as they come, and stops at the first failure."""
    while True:
        view = await at_state(
            handle,
            RunState.AWAITING_PLAN_APPROVAL,
            RunState.AWAITING_MR_REVIEW,
            RunState.COMPLETED,
            RunState.FAILED,
        )
        if view.state == RunState.AWAITING_PLAN_APPROVAL:
            await act(handle, "approve_plan")
        elif view.state == RunState.AWAITING_MR_REVIEW:
            await act(handle, "approve_mr")
        else:
            return


def fail_once(n8n_results: dict, name: str, message: str = "it broke") -> None:
    """The first call to a port operation fails with a non-retryable error, and later ones answer as before."""
    answer = n8n_results[name]
    failed = []

    def call(payload):
        if not failed:
            failed.append(payload)
            raise IntegrationError(422, message, False)
        return answer(payload) if callable(answer) else answer

    n8n_results[name] = call


def statuses(n8n) -> list[str]:
    return [p["status"] for name, p in n8n.calls if name == "tracker-set-status"]


def count(n8n, name: str) -> int:
    return len([1 for call, _ in n8n.calls if call == name])


# The step that fails, and the port operation that makes it fail.
PORT_STEPS = [
    (Step.fetch_ticket, "tracker-get-issue"),
    (Step.plan, "llm-plan"),
    (Step.open_mr, "codehost-open-mr"),
    (Step.comment, "tracker-comment"),
]


@pytest.mark.parametrize(("step", "operation"), PORT_STEPS)
async def test_a_run_that_fails_at_a_step_restarts_from_that_step_and_completes(
    skip_env, n8n_results, job_result, step, operation
):
    fail_once(n8n_results, operation)
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await drive_to_completion(handle)
        failed = await view_of(handle)

        assert failed.state == RunState.FAILED
        assert failed.error == {"step": step.value, "message": "it broke"}
        assert failed.gate is None
        assert statuses(n8n)[-1] == "failed"

        assert await act(handle, "restart") == {"state": "RUNNING"}
        await drive_to_completion(handle)
        view = await handle.result()

    assert view.state == RunState.COMPLETED
    assert view.error is None
    rows = [r for r in view.steps if r.step == step]
    assert [(r.iteration, r.status) for r in rows[:2]] == [
        (1, StepStatus.failed),
        (2, StepStatus.done),
    ]
    assert rows[0].last_error == "it broke"
    # A step that was done does not run again, and the plan, the job and the branch are the ones it had.
    assert count(n8n, "tracker-get-issue") == (2 if step == Step.fetch_ticket else 1)
    assert count(n8n, "llm-plan") == (2 if step == Step.plan else 1)
    assert len(runner.started) == 1
    assert view.mr["url"] == "https://example.test/pull/17"
    assert view.result["mr_url"] == "https://example.test/pull/17"
    assert "failed" in statuses(n8n)
    assert statuses(n8n)[-1] == "done"


async def test_a_restart_of_open_mr_and_comment_repeats_the_same_idempotent_write(
    skip_env, n8n_results, job_result
):
    fail_once(n8n_results, "codehost-open-mr")
    fail_once(n8n_results, "tracker-comment")
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await drive_to_completion(handle)
        await act(handle, "restart")
        await drive_to_completion(handle)
        assert (await view_of(handle)).error["step"] == "comment"
        await act(handle, "restart")
        view = await handle.result()

    assert view.state == RunState.COMPLETED
    opens = [p for name, p in n8n.calls if name == "codehost-open-mr"]
    comments = [p for name, p in n8n.calls if name == "tracker-comment"]
    assert len(opens) == 2
    assert {p["branch"] for p in opens} == {"agent/HOOK-102-aaaaaaaa"}
    assert len(comments) == 2
    assert len({p["marker"] for p in comments}) == 1
    assert len(runner.started) == 1


async def test_a_restart_of_implement_runs_a_new_job_and_keeps_the_plan(
    skip_env, n8n_results, job_result
):
    def make(job):
        if job["job_id"].endswith("-implement-1"):
            return {
                "outcome": "failed",
                "branch": job["repo"]["branch"],
                "usage": {"input_tokens": 5, "output_tokens": 5},
                "failure": {"reason": "no_changes", "message": "the harness changed nothing"},
                "commit_count": 0,
                "files_changed": [],
            }
        return job_result(job)

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(make)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await drive_to_completion(handle)
        failed = await view_of(handle)
        assert failed.error == {"step": "implement", "message": "the harness changed nothing"}

        await act(handle, "restart")
        await drive_to_completion(handle)
        view = await handle.result()

    assert view.state == RunState.COMPLETED
    assert [r.iteration for r in view.steps if r.step == Step.implement] == [1, 2]
    assert [j["job_id"] for j in runner.started] == [
        f"{RUN_ID}-implement-1",
        f"{RUN_ID}-implement-2",
    ]
    assert runner.started[0]["repo"] == runner.started[1]["repo"]
    assert count(n8n, "llm-plan") == 1
    assert [r.step for r in view.steps].count(Step.approve_plan) == 1


async def test_a_run_can_fail_and_restart_more_than_once(skip_env, n8n_results, job_result):
    attempts = {"n": 0}
    answer = n8n_results["tracker-get-issue"]

    def flaky(payload):
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise IntegrationError(422, f"failure {attempts['n']}", False)
        return answer

    n8n_results["tracker-get-issue"] = flaky
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await at_state(handle, RunState.FAILED)
        assert view.error["message"] == "failure 1"
        await act(handle, "restart")
        view = await at_state(handle, RunState.FAILED)
        assert view.error["message"] == "failure 2"
        await act(handle, "restart")
        await drive_to_completion(handle)
        view = await handle.result()

    assert [(r.step, r.iteration) for r in view.steps[:3]] == [
        (Step.fetch_ticket, i) for i in (1, 2, 3)
    ]
    assert view.state == RunState.COMPLETED


async def test_restart_is_refused_outside_failed_and_a_second_restart_is_too(
    skip_env, n8n_results, job_result
):
    fail_once(n8n_results, "tracker-get-issue")
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        await at_state(handle, RunState.FAILED)
        await act(handle, "restart")
        view = await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        assert view.error is None

        for state_action in ("restart", "approve_mr"):
            with pytest.raises(WorkflowUpdateFailedError) as excinfo:
                await act(handle, state_action)
            cause = excinfo.value.cause
            assert isinstance(cause, ApplicationError)
            assert (cause.type, cause.details[0]) == ("invalid_state", "AWAITING_PLAN_APPROVAL")


async def test_a_failed_run_refuses_the_other_gate_actions(skip_env, n8n_results, job_result):
    fail_once(n8n_results, "tracker-get-issue")
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        await at_state(handle, RunState.FAILED)

        for action in ("approve_plan", "approve_mr", "resume", "extend_budget"):
            with pytest.raises(WorkflowUpdateFailedError) as excinfo:
                await act(handle, action)
            assert excinfo.value.cause.type == "invalid_state"
            assert excinfo.value.cause.details[0] == "FAILED"


async def test_a_restart_does_not_reset_the_budget(skip_env, n8n_results, job_result):
    def spent(job):
        return {
            "outcome": "failed",
            "branch": job["repo"]["branch"],
            "usage": {"input_tokens": 100_000, "output_tokens": 90_000},
            "failure": {"reason": "harness_error", "message": "the harness crashed"},
            "commit_count": 0,
            "files_changed": [],
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(spent)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await drive_to_completion(handle)
        failed = await view_of(handle)
        assert failed.budget.phases["implement"].spent == 190_000

        await act(handle, "restart")
        view = await at_state(handle, RunState.BUDGET_EXCEEDED)

    assert view.gate["kind"] == "budget"
    assert view.gate["phase"] == "implement"
    assert view.budget.phases["implement"].spent == 190_000
    assert len(runner.started) == 1


async def test_cancel_at_failed_ends_the_run_and_puts_the_ticket_back_to_ready(
    skip_env, n8n_results, job_result
):
    fail_once(n8n_results, "codehost-open-mr")
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        await drive_to_completion(handle)
        assert (await view_of(handle)).state == RunState.FAILED

        assert await act(handle, "cancel") == {"state": "CANCELLED"}
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert view.error is None
    assert [(r.step, r.status, r.last_error) for r in view.steps][-1] == (
        Step.open_mr,
        StepStatus.failed,
        "it broke",
    )
    assert statuses(n8n)[-2:] == ["failed", "ready"]
