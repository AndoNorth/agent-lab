import asyncio
from datetime import timedelta

import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.models import RunInput, RunState, Step, StepStatus
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

TASK_QUEUE = "test-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"
PLAN_GATE = RunState.AWAITING_PLAN_APPROVAL
MR_GATE = RunState.AWAITING_MR_REVIEW


async def start(env, preset: str = "50k"):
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


async def test_happy_path_stops_at_both_gates_and_completes(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)

        view = await at_state(handle, PLAN_GATE)
        assert view.gate == {"kind": "plan", "plan_md": "## Plan\n1. Do it", "confidence": 0.9}
        assert view.current_step == Step.approve_plan
        assert view.steps[-1].status == StepStatus.waiting
        assert await act(handle, "approve_plan") == {"state": "RUNNING"}

        view = await at_state(handle, MR_GATE)
        assert view.gate["kind"] == "mr"
        assert view.gate["mr_url"].startswith("http")
        assert view.gate["summary"] == "Implements it"
        assert view.gate["files_changed"] == [{"path": "src/app.py", "additions": 24, "deletions": 3}]
        assert view.gate["commits"] == 1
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
    assert view.result["mr_url"].startswith("http")
    assert view.error is None


async def test_a_gate_waits_with_no_timeout(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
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


async def test_token_spend_is_tracked_per_phase(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        view = await handle.result()

    assert view.budget.phases["plan"].spent == 1_500
    assert view.budget.phases["implement"].spent == 4_000
    assert view.budget.spent_tokens == 5_500
    assert view.budget.cost_usd > 0


async def test_rejecting_the_plan_replans_with_the_feedback(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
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
    plan_calls = [payload for name, payload in n8n.calls if name == "llm-plan"]
    assert [p["feedback"] for p in plan_calls] == [None, "too vague"]
    assert plan_calls[1]["max_tokens"] < plan_calls[0]["max_tokens"]
    implement_calls = [payload for name, payload in n8n.calls if name == "llm-implement"]
    assert "too vague" in implement_calls[0]["plan_md"]


async def test_requesting_changes_adds_a_commit_to_the_same_mr(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        first = await at_state(handle, MR_GATE)
        first_gate = dict(first.gate)
        await act(handle, "request_changes", {"feedback": "missing tests"})

        second = await at_state(handle, MR_GATE)
        assert second.gate["mr_url"] == first_gate["mr_url"]
        assert second.gate["commits"] == 2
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
    implement_calls = [payload for name, payload in n8n.calls if name == "llm-implement"]
    assert [p["feedback"] for p in implement_calls] == [None, "missing tests"]
    assert [name for name, _ in n8n.calls].count("llm-plan") == 1


async def test_an_identical_rework_does_not_add_a_second_commit(skip_env, n8n_results):
    n8n_results["llm-implement"] = lambda payload: {
        "summary": "same", "files_changed": [], "diff": "+same\n",
        "usage": {"input_tokens": 10, "output_tokens": 10}, "rate_limit": {},
    }
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "request_changes", {"feedback": "again"})
        view = await at_state(handle, MR_GATE)

    assert view.gate["commits"] == 1


async def test_an_action_for_another_state_is_rejected_and_changes_nothing(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        before = await at_state(handle, PLAN_GATE)

        for action, payload in [("approve_mr", None), ("request_changes", {"feedback": "x"}), ("cancel", None), ("nope", None)]:
            with pytest.raises(WorkflowUpdateFailedError) as excinfo:
                await act(handle, action, payload)
            error = update_error(excinfo)
            assert error.type == "invalid_state"
            assert error.details == ("AWAITING_PLAN_APPROVAL",)

        after = await view_of(handle)
        assert after == before


async def test_a_repeated_approve_is_rejected(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")

        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "approve_plan")

        assert update_error(excinfo).type == "invalid_state"
        view = await at_state(handle, MR_GATE)
        assert [s.iteration for s in view.steps if s.step == Step.implement] == [1]


async def test_two_simultaneous_approves_let_exactly_one_through(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)

        results = await asyncio.gather(
            act(handle, "approve_plan"), act(handle, "approve_plan"), return_exceptions=True
        )

    assert sorted(type(r).__name__ for r in results) == ["WorkflowUpdateFailedError", "dict"]


@pytest.mark.parametrize("payload", [None, {}, {"feedback": ""}, {"feedback": "   "}, {"feedback": 3}, {"feedback": "x" * 2001}])
async def test_feedback_actions_need_feedback(skip_env, n8n_results, payload):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)

        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "reject_plan", payload)

        assert update_error(excinfo).type == "invalid_payload"
        assert (await view_of(handle)).state == PLAN_GATE


async def test_a_step_failing_after_a_gate_ends_the_run_failed_with_no_gate(skip_env, n8n_results):
    def broken(payload):
        raise IntegrationError(400, "invalid request", False)

    n8n_results["llm-implement"] = broken
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await handle.result()

        queried = await view_of(handle)

    assert view.state == RunState.FAILED
    assert view.gate is None
    assert view.error == {"step": "implement", "message": "invalid request"}
    assert [(s.step, s.status) for s in view.steps][-2:] == [
        (Step.approve_plan, StepStatus.done), (Step.implement, StepStatus.failed),
    ]
    assert queried.state == RunState.FAILED


async def test_query_returns_the_same_view(skip_env, n8n_results):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()
        queried = await view_of(handle)

    assert queried.state == RunState.COMPLETED
    assert queried.budget.phases["implement"].spent == 4_000


async def test_unknown_ticket_fails_fast(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error == {"step": "fetch_ticket", "message": "Issue does not exist"}
    assert [s.step for s in view.steps] == [Step.fetch_ticket]
    assert view.steps[0].status == StepStatus.failed
    assert view.gate is None
    assert len(n8n.calls) == 1


async def test_retryable_errors_stop_after_five_attempts(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(503, "n8n is down", True))
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert len(n8n.calls) == 5


async def test_contract_breaking_ticket_payload_fails_the_run(skip_env, ticket):
    broken = {k: v for k, v in ticket.items() if k != "summary"}
    n8n = FakeIntegrationClient(results={"jira-get-issue": broken})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert "summary" in view.error["message"]


async def test_contract_breaking_llm_payload_fails_the_run(skip_env, n8n_results):
    n8n_results["llm-plan"] = lambda payload: {"plan_md": "x"}
    n8n = FakeIntegrationClient(results=n8n_results)
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await (await start(skip_env)).result()

    assert view.state == RunState.FAILED
    assert view.error["step"] == "plan"
    assert "confidence" in view.error["message"]
