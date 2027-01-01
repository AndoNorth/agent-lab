import asyncio
import contextlib
import json
from datetime import datetime, timedelta

import pytest
from temporalio.api.enums.v1 import EventType
from temporalio.client import (
    WorkflowExecutionStatus,
    WorkflowFailureError,
    WorkflowUpdateFailedError,
)
from temporalio.exceptions import ApplicationError
from temporalio.worker import Worker

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities
from ticket_agent.budget import CACHE_READS_PER_TOKEN, cost_usd
from ticket_agent.models import RunInput, RunState, RunView, Step, StepStatus
from ticket_agent.registry import Registry
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

QUEUE = "test-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"
PLAN_GATE = RunState.AWAITING_PLAN_APPROVAL
MR_GATE = RunState.AWAITING_MR_REVIEW


def worker(env, n8n, runner, **extra):
    acts = Activities(
        n8n, n8n, n8n, runner, poll_interval_s=0, artifact_key="artifact-key", **extra
    )
    return build_worker(env.client, acts, QUEUE)


def calls(n8n, name):
    return [payload for call, payload in n8n.calls if call == name]


async def start(env, preset: str = "200k"):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", preset), id=RUN_ID, task_queue=QUEUE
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


async def failed_view(env, handle):
    """FAILED waits for a restart, so the run is read there. The sleep runs the retries in skipped time."""
    await env.sleep(timedelta(minutes=2))
    return await at_state(handle, RunState.FAILED)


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
        assert view.gate["files_changed"] == [
            {"path": "src/app.py", "additions": 24, "deletions": 3}
        ]
        assert view.gate["commits"] == 1
        assert view.mr == {
            "id": "17",
            "url": "https://example.test/pull/17",
            "branch": "agent/HOOK-102-aaaaaaaa",
            "commits": 1,
        }
        assert view.steps[-1].step == Step.review_mr
        assert view.steps[-1].status == StepStatus.waiting
        await act(handle, "approve_mr")

        view = await handle.result()

    assert view.state == RunState.COMPLETED
    assert view.gate is None
    assert [s.step for s in view.steps] == [
        Step.fetch_ticket,
        Step.plan,
        Step.approve_plan,
        Step.implement,
        Step.open_mr,
        Step.review_mr,
        Step.comment,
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
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == [
        "running",
        "needs-input",
        "running",
        "in-review",
        "done",
    ]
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


async def test_token_spend_is_tracked_per_phase_and_local_models_cost_nothing(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.budget.phases["plan"].spent == 1_500
    assert view.budget.phases["implement"].spent == 4_000
    assert view.budget.spent_tokens == 5_500
    assert view.budget.cost_usd == 0


async def test_cache_tokens_count_against_the_budget_and_are_recorded(
    skip_env, n8n_results, job_result
):
    def with_cache(job: dict) -> dict:
        result = job_result(job)
        result["usage"] = {
            **result["usage"],
            "cache_read_tokens": 30_000,
            "cache_creation_tokens": 2_000,
        }
        return result

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(with_cache)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.budget.phases["implement"].spent == 4_000 + 30_000 // CACHE_READS_PER_TOKEN + 2_000
    row = next(r for r in view.steps if r.step == "implement")
    assert row.detail["cache_read_tokens"] == 30_000
    assert row.detail["cache_creation_tokens"] == 2_000


async def test_a_hosted_model_is_priced(skip_env, n8n_results, job_result):
    n8n_results["llm-plan"] = lambda payload: {
        "outcome": "plan",
        "plan_md": "p",
        "confidence": 0.5,
        "usage": {
            "input_tokens": 1_000,
            "output_tokens": 100,
            "model": "anthropic/claude-sonnet-5-5",
        },
    }
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    # Sonnet 5.5's list rates: 1,000 x 2.00 + 100 x 10.00 per million. The implement job's local model costs nothing.
    assert view.budget.cost_usd == pytest.approx(0.003)


async def test_a_step_is_priced_by_its_request_count_where_haiku_5_5_has_two_rate_cards(
    skip_env, n8n_results, job_result
):
    # Anthropic's pricing page bills Haiku 5.5 prompts over 100,000 tokens at 0.50/2.50/0.05/0.625. The real implement
    # session's counts, with the cache reads of a larger repo, over three requests of about 129,000 prompt tokens each.
    def long_session(job: dict) -> dict:
        usage = {
            "input_tokens": 6,
            "output_tokens": 1_566,
            "cache_read_tokens": 380_000,
            "cache_creation_tokens": 7_233,
            "requests": 3,
            "model": "claude-haiku-5-5",
        }
        return {**job_result(job), "usage": usage}

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(long_session)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    row = next(r for r in view.steps if r.step == "implement")
    # 6 x 0.50 + 1,566 x 2.50 + 380,000 x 0.05 + 7,233 x 0.625 per million.
    assert row.cost_usd == pytest.approx(0.027438625, abs=1e-6)


async def test_rejecting_the_plan_replans_with_the_feedback_and_reuses_the_digest(
    skip_env, n8n_results, job_result
):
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
        assert [(s.iteration, s.status) for s in gates] == [
            (1, StepStatus.done),
            (2, StepStatus.waiting),
        ]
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


async def test_requesting_changes_runs_another_job_on_the_same_branch_and_comments_on_the_mr(
    skip_env, n8n_results, job_result
):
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
        assert [(s.iteration, s.status) for s in reviews] == [
            (1, StepStatus.done),
            (2, StepStatus.waiting),
        ]
        assert second.budget.phases["implement"].spent == 8_000
        # The plan is not redone.
        assert [s.iteration for s in second.steps if s.step == Step.plan] == [1]

        await act(handle, "approve_mr")
        view = await handle.result()

    assert view.state == RunState.COMPLETED
    assert [j["job_id"] for j in runner.started] == [
        f"{RUN_ID}-implement-1",
        f"{RUN_ID}-implement-2",
    ]
    assert [j["feedback"] for j in runner.started] == [None, "missing tests"]
    assert {j["repo"]["branch"] for j in runner.started} == {"agent/HOOK-102-aaaaaaaa"}
    assert len(calls(n8n, "llm-plan")) == 1
    (rework,) = calls(n8n, "codehost-comment-mr")
    assert rework["mr_id"] == "17"
    assert rework["marker"] == f"<!-- ticket-agent run={RUN_ID} kind=rework-1 -->"
    assert "missing tests" in rework["body"]
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == [
        "running",
        "needs-input",
        "running",
        "in-review",
        "running",
        "in-review",
        "done",
    ]


async def test_a_failing_rework_comment_is_a_warning_not_a_failure(
    skip_env, n8n_results, job_result
):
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


async def test_a_tracker_sync_failure_is_a_warning_and_the_run_carries_on(
    skip_env, n8n_results, job_result
):
    def broken(payload):
        raise IntegrationError(
            403, "GitHub rejected the token or the token lacks a permission", False
        )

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


async def test_an_action_for_another_state_is_rejected_and_changes_nothing(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        before = await at_state(handle, PLAN_GATE)

        for action, payload in [
            ("approve_mr", None),
            ("request_changes", {"feedback": "x"}),
            ("nope", None),
        ]:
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


@pytest.mark.parametrize(
    "payload",
    [None, {}, {"feedback": ""}, {"feedback": "   "}, {"feedback": 3}, {"feedback": "x" * 2001}],
)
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


async def test_a_failed_job_ends_the_run_failed_with_the_reason_and_marks_the_ticket(
    skip_env, n8n_results
):
    def failed(job):
        return {
            "outcome": "failed",
            "branch": job["repo"]["branch"],
            "usage": {"input_tokens": 5, "output_tokens": 5},
            "failure": {"reason": "no_changes", "message": "the harness changed nothing"},
            "commit_count": 0,
            "files_changed": [],
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(failed)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await failed_view(skip_env, handle)
        queried = await view_of(handle)

    assert view.state == RunState.FAILED
    assert view.gate is None
    assert view.error == {"step": "implement", "message": "the harness changed nothing"}
    assert [(s.step, s.status) for s in view.steps][-2:] == [
        (Step.approve_plan, StepStatus.done),
        (Step.implement, StepStatus.failed),
    ]
    assert view.budget.phases["implement"].spent == 10
    assert calls(n8n, "tracker-set-status")[-1] == {"ticket_id": "HOOK-102", "status": "failed"}
    assert not calls(n8n, "codehost-open-mr")
    assert queried.state == RunState.FAILED


async def test_an_interrupted_job_is_not_handled_in_this_build_and_fails_the_run(
    skip_env, n8n_results
):
    outcome = "interrupted"
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(
        lambda job: {
            "outcome": outcome,
            "branch": job["repo"]["branch"],
            "usage": {},
            "commit_count": 0,
            "files_changed": [],
        }
    )
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await failed_view(skip_env, handle)

    assert view.state == RunState.FAILED
    assert outcome in view.error["message"]


async def test_a_step_failing_after_a_gate_ends_the_run_failed_with_no_gate(
    skip_env, n8n_results, job_result
):
    def broken(payload):
        raise IntegrationError(422, "Validation Failed", False)

    n8n_results["codehost-open-mr"] = broken
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await failed_view(skip_env, handle)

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


async def test_a_step_that_succeeded_on_a_retry_keeps_the_lost_attempts_tokens_and_error(
    skip_env, n8n_results, job_result
):
    """Metrics story 15 (#226): the retry count and the tokens of an attempt that was lost before the one that returned."""
    lost = {
        "attempt": 1,
        "tokens": 1_200,
        "error": "the runner restarted while the job ran",
    }

    def make(job):
        result = job_result(job)
        return (
            {**result, "attempts_usage": [lost]}
            if job.get("kind", "implement") == "implement"
            else result
        )

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(make)
    original_get = runner.get
    first = {"yes": True}

    async def get(job_id):
        if first.pop("yes", False):
            return {"state": "lost", "attempts": [lost]}
        return await original_get(job_id)

    runner.get = get
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)
        for _ in range(100):
            if run_records(runner):
                break
            await asyncio.sleep(0.05)

    row = next(r for r in view.steps if r.step == Step.implement)
    assert row.attempts == 2
    assert row.detail["attempts_usage"] == [lost]
    record = next(r for r in run_records(runner)[-1]["steps"] if r["step"] == "implement")
    assert record["attempts"] == 2
    assert record["detail"]["attempts_usage"] == [lost]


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
        view = await failed_view(skip_env, await start(skip_env))

    assert view.state == RunState.FAILED
    assert view.error == {"step": "fetch_ticket", "message": "Issue does not exist"}
    assert [s.step for s in view.steps] == [Step.fetch_ticket]
    assert view.steps[0].status == StepStatus.failed
    assert view.gate is None
    assert [name for name, _ in n8n.calls][:1] == ["tracker-get-issue"]


async def test_retryable_errors_stop_after_five_attempts(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(503, "n8n is down", True))
    async with worker(skip_env, n8n, FakeRunner()):
        view = await failed_view(skip_env, await start(skip_env))

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert len(calls(n8n, "tracker-get-issue")) == 5


async def test_contract_breaking_ticket_payload_fails_the_run(skip_env, ticket):
    broken = {k: v for k, v in ticket.items() if k != "title"}
    n8n = FakeIntegrationClient(
        results={"tracker-get-issue": broken, "tracker-set-status": {"status": "failed"}}
    )
    async with worker(skip_env, n8n, FakeRunner()):
        view = await failed_view(skip_env, await start(skip_env))

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert "title" in view.error["message"]


async def test_contract_breaking_llm_payload_fails_the_run(skip_env, n8n_results, job_result):
    n8n_results["llm-plan"] = lambda payload: {"outcome": "plan", "plan_md": "x", "usage": {}}
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        view = await failed_view(skip_env, await start(skip_env))

    assert view.state == RunState.FAILED
    assert view.error["step"] == "plan"
    assert "confidence" in view.error["message"]


async def test_cancel_at_the_plan_gate_ends_the_run_and_puts_the_ticket_back_to_ready(
    skip_env, n8n_results, job_result
):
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


async def test_cancel_at_the_mr_gate_and_a_second_cancel_is_rejected(
    skip_env, n8n_results, job_result
):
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


async def test_a_tracker_that_is_down_does_not_hold_a_cancelled_run_open(
    skip_env, n8n_results, job_result
):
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
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == [
        "running",
        "needs-input",
        "ready",
    ]  # one attempt at ready
    assert [w["kind"] for w in view.warnings] == ["tracker_sync"]


class _HeldStatusWrite(FakeIntegrationClient):
    """Holds the tracker write of one status open until the test lets it finish."""

    def __init__(self, results: dict, status: str) -> None:
        super().__init__(results=results)
        self.status = status
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    async def call(self, name: str, payload: dict, timeout_s: float | None = None):
        if name == "tracker-set-status" and payload["status"] == self.status:
            self.held.set()
            await self.release.wait()
        return await super().call(name, payload, timeout_s)


class _HeldPut(FakeRunner):
    """Holds the first store of one artifact open until the test lets it finish."""

    def __init__(self, result, name: str) -> None:
        super().__init__(result)
        self.name = name
        self.held = asyncio.Event()
        self.release = asyncio.Event()

    async def put_artifact(
        self, run_id: str, name: str, content: str, step: str, key: str, job_id: str = ""
    ) -> dict:
        if name == self.name and not self.release.is_set():
            self.held.set()
            await self.release.wait()
        return await super().put_artifact(run_id, name, content, step, key, job_id)


async def _end(handle) -> tuple[WorkflowExecutionStatus, RunView]:
    """Temporal's status for the run once it has had ten seconds to close, and the run's view."""
    with contextlib.suppress(TimeoutError, WorkflowFailureError):
        await asyncio.wait_for(handle.result(), timeout=10)
    return (await handle.describe()).status, await view_of(handle)


async def _has_pending_workflow_task(handle) -> bool:
    return (await handle.describe()).raw_description.HasField("pending_workflow_task")


async def _history(handle) -> list:
    return list((await handle.fetch_history()).events)


def _completion_of(events: list, activity: str):
    """The completed event of the first `activity` in the history, or None."""
    scheduled = {
        e.event_id
        for e in events
        if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_SCHEDULED
        and e.activity_task_scheduled_event_attributes.activity_type.name == activity
    }
    return next(
        (
            e
            for e in events
            if e.event_type == EventType.EVENT_TYPE_ACTIVITY_TASK_COMPLETED
            and e.activity_task_completed_event_attributes.scheduled_event_id in scheduled
        ),
        None,
    )


async def _has_completed(handle, activity: str) -> bool:
    return _completion_of(await _history(handle), activity) is not None


async def test_a_cancel_taken_in_the_workflow_task_of_a_finished_activity_ends_the_run(
    local_env, n8n_results, job_result, eventually
):
    """A cancel accepted in the same workflow task as an activity's completion was lost: the run answered CANCELLED,
    then went on to the plan gate and held its ticket."""
    n8n = _HeldStatusWrite(n8n_results, "running")
    acts = Activities(
        n8n, n8n, n8n, FakeRunner(job_result), poll_interval_s=0, artifact_key="artifact-key"
    )
    client = local_env.client
    async with Worker(client, task_queue=QUEUE, activities=acts.all):
        # With no workflow cache there is no sticky queue, so the next workflow task waits for any workflow worker.
        async with Worker(
            client, task_queue=QUEUE, workflows=[TicketToMrWorkflow], max_cached_workflows=0
        ):
            handle = await start(local_env)
            await n8n.held.wait()
        # No workflow worker is polling: the cancel opens a workflow task, and the status write's completion joins it.
        cancel = asyncio.create_task(act(handle, "cancel"))
        await eventually(lambda: _has_pending_workflow_task(handle))
        n8n.release.set()
        await eventually(lambda: _has_completed(handle, "sync_tracker_status"))
        async with Worker(client, task_queue=QUEUE, workflows=[TicketToMrWorkflow]):
            assert await cancel == {"state": "CANCELLED"}
            status, view = await _end(handle)
            events = await _history(handle)

    completed = _completion_of(events, "sync_tracker_status")
    # The workflow task that started after the write finished is the one that accepted the cancel.
    after = [e.event_type for e in events if e.event_id > completed.event_id][:3]
    assert after == [
        EventType.EVENT_TYPE_WORKFLOW_TASK_STARTED,
        EventType.EVENT_TYPE_WORKFLOW_TASK_COMPLETED,
        EventType.EVENT_TYPE_WORKFLOW_EXECUTION_UPDATE_ACCEPTED,
    ]
    assert (status, view.state) == (WorkflowExecutionStatus.COMPLETED, RunState.CANCELLED)
    assert [s.step for s in view.steps] == [Step.fetch_ticket]
    assert calls(n8n, "codehost-get-digest") == []
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == ["running", "ready"]


async def test_cancel_is_rejected_once_the_run_has_finished(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await approve_through(handle)
        with pytest.raises(Exception):
            await act(handle, "cancel")


# The tool use of a live pass's implement job, which refused one Bash cd. scripts/check-live.sh reads it from the
# implement row's detail in the run view to fail a run whose Edit or Write was refused.
LIVE_TOOL_USE = {
    "calls": {"Read": 2, "Edit": 2, "Bash": 3},
    "errors": {"Bash": 1},
    "refused": {"allow:Bash(cd)": 1},
    "skills": {},
    "agents": {},
    "scripts": {},
}


async def test_steps_carry_the_model_and_the_job_for_the_run_page(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(
        lambda job: {**job_result(job), "turns": 4, "tool_calls": 7, "tool_use": LIVE_TOOL_USE}
    )
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    plan = next(s for s in view.steps if s.step == Step.plan)
    implement = next(s for s in view.steps if s.step == Step.implement)
    assert plan.detail == {"model": "mock/fixed", "input_tokens": 900, "output_tokens": 600}
    assert implement.detail == {
        "job_id": f"{RUN_ID}-implement-1",
        "model": "mock/fixed",
        "input_tokens": 2_400,
        "output_tokens": 1_600,
        "turns": 4,
        "tool_calls": 7,
        "tool_use": LIVE_TOOL_USE,
    }


ANSWER_GATE = RunState.AWAITING_ANSWER
USAGE = {"input_tokens": 900, "output_tokens": 600, "model": "mock/fixed"}


def asking_model(n8n_results, rounds: int, *, obeys_cap: bool = True):
    """A plan model that asks `rounds` times, and then plans quoting every answer it was given.

    One that does not obey the cap keeps asking even when told not to.
    """

    def plan(payload: dict) -> dict:
        answers = payload["answers"] or []
        asked = len(answers) // 2
        if asked < rounds and (payload["allow_questions"] or not obeys_cap):
            return {
                "outcome": "questions",
                "usage": USAGE,
                "questions": [
                    {"id": "x", "text": f"Round {asked + 1}: which payment?"},
                    {"id": "y", "text": "Which currency?"},
                ],
            }
        quoted = "; ".join(a["answer"] for a in answers) or "no answers"
        return {
            "outcome": "plan",
            "plan_md": f"## Plan\n1. Use {quoted}",
            "confidence": 0.8,
            "usage": USAGE,
        }

    n8n_results["llm-plan"] = plan


def answers_for(view, text: str = "card") -> dict:
    return {
        "answers": [{"id": q["id"], "text": f"{text} {q['id']}"} for q in view.gate["questions"]]
    }


async def _next_gate(handle, round_no: int):
    """The question gate of a later round, once the run has left the earlier one."""
    for _ in range(200):
        view = await view_of(handle)
        if view.state == ANSWER_GATE and view.gate["round"] == round_no:
            return view
        await asyncio.sleep(0.05)
    raise AssertionError(f"round {round_no} never asked")


async def test_a_plan_that_asks_waits_for_answers_and_then_plans_with_them(
    skip_env, n8n_results, job_result
):
    asking_model(n8n_results, rounds=1)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)

        view = await at_state(handle, ANSWER_GATE)
        assert view.gate == {
            "kind": "questions",
            "asked_by": "plan",
            "round": 1,
            "questions": [
                {"id": "q1", "text": "Round 1: which payment?"},
                {"id": "q2", "text": "Which currency?"},
            ],
        }
        assert view.current_step == Step.answer
        assert [(s.step, s.status) for s in view.steps][-2:] == [
            (Step.plan, StepStatus.done),
            (Step.answer, StepStatus.waiting),
        ]
        assert view.budget.phases["plan"].spent == 1_500

        assert await act(handle, "answer", answers_for(view)) == {"state": "RUNNING"}
        view = await at_state(handle, PLAN_GATE)
        assert view.gate["plan_md"] == "## Plan\n1. Use card q1; card q2"
        plans = [s for s in view.steps if s.step == Step.plan]
        assert [(s.iteration, s.answers) for s in plans] == [
            (1, None),
            (
                2,
                [
                    {"question": "Round 1: which payment?", "answer": "card q1"},
                    {"question": "Which currency?", "answer": "card q2"},
                ],
            ),
        ]
        assert view.budget.phases["plan"].spent == 3_000
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        done = await handle.result()

    assert done.state == RunState.COMPLETED
    assert [c["allow_questions"] for c in calls(n8n, "llm-plan")] == [True, True]
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == [
        "running",
        "needs-input",
        "running",
        "needs-input",
        "running",
        "in-review",
        "done",
    ]
    assert len(calls(n8n, "codehost-get-digest")) == 1


async def test_a_run_waiting_for_answers_survives_a_worker_restart(
    skip_env, n8n_results, job_result
):
    asking_model(n8n_results, rounds=1)
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    acts = Activities(n8n, n8n, n8n, runner, poll_interval_s=0)
    # The first process caches no workflow, so it leaves no sticky queue behind that the next one would wait out.
    first = Worker(
        skip_env.client,
        task_queue=QUEUE,
        workflows=[TicketToMrWorkflow],
        activities=acts.all,
        max_cached_workflows=0,
    )

    async with first:
        handle = await start(skip_env)
        asked = await at_state(handle, ANSWER_GATE)

    async with worker(skip_env, n8n, runner):
        view = await view_of(handle)
        assert view.state == ANSWER_GATE
        assert view.gate == asked.gate
        await act(handle, "answer", answers_for(view))
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        done = await handle.result()

    assert done.state == RunState.COMPLETED
    assert len(calls(n8n, "llm-plan")) == 2


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {},
        {"answers": "card"},
        {"answers": []},
        {"answers": [{"id": "q1", "text": "card"}]},
        {"answers": [{"id": "q1", "text": "card"}, {"id": "q1", "text": "again"}]},
        {"answers": [{"id": "q1", "text": "card"}, {"id": "q9", "text": "card"}]},
        {
            "answers": [
                {"id": "q1", "text": "card"},
                {"id": "q2", "text": "card"},
                {"id": "q3", "text": "card"},
            ]
        },
        {"answers": [{"id": "q1", "text": "card"}, {"id": "q2", "text": ""}]},
        {"answers": [{"id": "q1", "text": "card"}, {"id": "q2", "text": "   "}]},
        {"answers": [{"id": "q1", "text": "card"}, {"id": "q2", "text": "x" * 2001}]},
        {"answers": [{"id": "q1", "text": "card"}, {"id": "q2", "text": 7}]},
        {"answers": [{"id": "q1", "text": "card"}, "q2"]},
    ],
)
async def test_bad_answers_are_rejected_and_the_run_keeps_waiting(
    skip_env, n8n_results, job_result, payload
):
    asking_model(n8n_results, rounds=1)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        before = await at_state(handle, ANSWER_GATE)

        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "answer", payload)

        assert update_error(excinfo).type == "invalid_payload"
        assert await view_of(handle) == before
        good = {"answers": [{"id": "q1", "text": "x" * 2000}, {"id": "q2", "text": "usd"}]}
        assert await act(handle, "answer", good) == {"state": "RUNNING"}


async def test_actions_for_the_wrong_state_are_rejected_around_a_question(
    skip_env, n8n_results, job_result
):
    asking_model(n8n_results, rounds=1)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await at_state(handle, ANSWER_GATE)

        for action, payload in [
            ("approve_plan", None),
            ("reject_plan", {"feedback": "x"}),
            ("approve_mr", None),
        ]:
            with pytest.raises(WorkflowUpdateFailedError) as excinfo:
                await act(handle, action, payload)
            assert update_error(excinfo).type == "invalid_state"
            assert update_error(excinfo).details == ("AWAITING_ANSWER",)

        await act(handle, "answer", answers_for(view))
        await at_state(handle, PLAN_GATE)
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "answer", answers_for(view))
        assert update_error(excinfo).type == "invalid_state"
        assert update_error(excinfo).details == ("AWAITING_PLAN_APPROVAL",)


async def test_the_round_cap_tells_the_model_to_stop_asking_and_a_plan_follows(
    skip_env, n8n_results, job_result
):
    asking_model(n8n_results, rounds=9)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        first = await at_state(handle, ANSWER_GATE)
        assert first.gate["round"] == 1
        await act(handle, "answer", answers_for(first, "one"))
        second = await _next_gate(handle, 2)
        assert second.gate["round"] == 2
        await act(handle, "answer", answers_for(second, "two"))
        planned = await at_state(handle, PLAN_GATE)

    assert [c["allow_questions"] for c in calls(n8n, "llm-plan")] == [True, True, False]
    assert len(calls(n8n, "llm-plan")[-1]["answers"]) == 4
    assert planned.gate["plan_md"] == "## Plan\n1. Use one q1; one q2; two q1; two q2"
    assert [s.step for s in planned.steps].count(Step.answer) == 2


async def test_a_model_that_keeps_asking_past_the_cap_still_gets_a_plan_the_gate_flags(
    skip_env, n8n_results, job_result
):
    asking_model(n8n_results, rounds=99, obeys_cap=False)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        first = await at_state(handle, ANSWER_GATE)
        await act(handle, "answer", answers_for(first))
        second = await _next_gate(handle, 2)
        await act(handle, "answer", answers_for(second))
        view = await at_state(handle, PLAN_GATE)
        assert view.gate["confidence"] == 0.2
        assert "Round 3: which payment?" in view.gate["plan_md"]
        assert "Which currency?" in view.gate["plan_md"]
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        done = await handle.result()

    assert done.state == RunState.COMPLETED
    assert [c["allow_questions"] for c in calls(n8n, "llm-plan")] == [True, True, False]


async def test_questions_are_limited_in_number_and_length_and_get_ids_from_the_workflow(
    skip_env, n8n_results, job_result
):
    n8n_results["llm-plan"] = lambda payload: (
        {"outcome": "plan", "plan_md": "p", "confidence": 0.5, "usage": USAGE}
        if payload["answers"]
        else {
            "outcome": "questions",
            "usage": USAGE,
            "questions": ["", "  ", *[f"{n} " + "x" * 400 for n in range(7)]],
        }
    )
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await at_state(handle, ANSWER_GATE)

    questions = view.gate["questions"]
    assert [q["id"] for q in questions] == ["q1", "q2", "q3", "q4", "q5"]
    assert all(len(q["text"]) == 300 for q in questions)


async def test_a_reply_with_no_usable_question_becomes_a_plan_and_not_an_empty_gate(
    skip_env, n8n_results, job_result
):
    n8n_results["llm-plan"] = lambda payload: {
        "outcome": "questions",
        "usage": USAGE,
        "questions": [" "],
    }
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await at_state(handle, PLAN_GATE)

    assert view.gate["confidence"] == 0.2
    assert len(calls(n8n, "llm-plan")) == 1


def asking_job(rounds: int, *, obeys_cap: bool = True):
    """A harness that asks `rounds` times and then finishes, with the done result of the `job_result` fixture."""

    def make(job: dict, done) -> dict:
        asked = len(job["answers"] or []) // 2
        if asked < rounds and (job["allow_questions"] or not obeys_cap):
            return {
                "outcome": "needs_input",
                "branch": job["repo"]["branch"],
                "commit_count": 0,
                "files_changed": [],
                "questions": [{"id": "z", "text": "Which retry limit?"}, "Which backoff?"],
                "usage": {
                    "input_tokens": 500,
                    "output_tokens": 100,
                    "requests": 1,
                    "model": "mock/fixed",
                },
            }
        return done(job)

    return make


async def test_an_implement_job_that_needs_input_asks_and_the_next_job_gets_the_answers(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(lambda job: asking_job(1)(job, job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")

        view = await at_state(handle, ANSWER_GATE)
        assert view.gate == {
            "kind": "questions",
            "asked_by": "implement",
            "round": 1,
            "questions": [
                {"id": "q1", "text": "Which retry limit?"},
                {"id": "q2", "text": "Which backoff?"},
            ],
        }
        assert view.budget.phases["implement"].spent == 600
        assert not calls(n8n, "codehost-open-mr")
        await act(handle, "answer", answers_for(view, "five"))
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        done = await handle.result()

    assert done.state == RunState.COMPLETED
    assert [j["job_id"] for j in runner.started] == [
        f"{RUN_ID}-implement-1",
        f"{RUN_ID}-implement-2",
    ]
    assert [j["allow_questions"] for j in runner.started] == [True, True]
    assert runner.started[0]["answers"] is None
    assert runner.started[1]["answers"] == [
        {"question": "Which retry limit?", "answer": "five q1"},
        {"question": "Which backoff?", "answer": "five q2"},
    ]
    implements = [s for s in done.steps if s.step == Step.implement]
    assert [(s.iteration, s.answers is not None) for s in implements] == [(1, False), (2, True)]
    assert [c["status"] for c in calls(n8n, "tracker-set-status")] == [
        "running",
        "needs-input",
        "running",
        "needs-input",
        "running",
        "in-review",
        "done",
    ]
    assert len(calls(n8n, "llm-plan")) == 1


async def test_an_implement_job_that_asks_past_the_cap_fails_the_run(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(lambda job: asking_job(99, obeys_cap=False)(job, job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        first = await at_state(handle, ANSWER_GATE)
        await act(handle, "answer", answers_for(first))
        second = await _next_gate(handle, 2)
        await act(handle, "answer", answers_for(second))
        view = await failed_view(skip_env, handle)

    assert [j["allow_questions"] for j in runner.started] == [True, True, False]
    assert view.state == RunState.FAILED
    assert view.error == {
        "step": "implement",
        "message": "the agent asked for input after the question limit",
    }
    assert calls(n8n, "tracker-set-status")[-1]["status"] == "failed"


async def test_an_implement_job_that_needs_input_without_a_question_fails_the_run(
    skip_env, n8n_results
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(
        lambda job: {
            "outcome": "needs_input",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {},
            "questions": [],
        }
    )
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await failed_view(skip_env, handle)

    assert view.state == RunState.FAILED
    assert view.error["message"] == "the agent asked for input without a question"


READ_ONLY = {"read_only": True, "applied": False, "message": "the JIRA tracker is read-only"}


async def test_a_read_only_tracker_skips_the_writes_and_the_run_completes(
    skip_env, n8n_results, job_result, ticket
):
    n8n = FakeIntegrationClient(
        results={
            **n8n_results,
            "tracker-get-issue": {**ticket, "status": None, "read_only": True},
            "tracker-set-status": {**READ_ONLY, "wanted": "In Progress"},
            "tracker-comment": READ_ONLY,
        }
    )
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.state == RunState.COMPLETED
    assert view.warnings == [] and view.error is None
    assert view.ticket["read_only"] is True
    by_step = {s.step: s for s in view.steps}
    assert by_step[Step.comment].status == StepStatus.skipped
    assert by_step[Step.comment].detail == {"skipped": READ_ONLY["message"]}
    assert by_step[Step.fetch_ticket].status == StepStatus.done
    assert [s.status for s in view.steps].count(StepStatus.skipped) == 1
    assert {w["kind"] for w in view.skipped} == {"tracker_status", "tracker_comment"}
    assert any("status in-review not written" in w["message"] for w in view.skipped)
    # What the tracker names for a person to do is kept on the skip, and a skip that names nothing has no such key.
    assert {w.get("wanted") for w in view.skipped if w["kind"] == "tracker_status"} == {
        "In Progress"
    }
    assert all("wanted" not in w for w in view.skipped if w["kind"] == "tracker_comment")
    assert view.result == {"mr_url": "https://example.test/pull/17", "comment_id": None}
    # Each distinct status is asked once and answered once: a skip is not retried.
    statuses = [p["status"] for p in calls(n8n, "tracker-set-status")]
    assert statuses == ["running", "needs-input", "running", "in-review", "done"]
    assert len(calls(n8n, "tracker-comment")) == 1


async def test_workflow_uses_plan_session_only_with_a_handle(skip_env, n8n_results, job_result):
    def runner_result(job):
        if job["kind"] != "plan":
            return job_result(job)
        return {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {"input_tokens": 10, "output_tokens": 5, "requests": 2, "model": "claude"},
            "plan": {"outcome": "plan", "plan_md": "## Session plan", "confidence": "high"},
        }

    # Without a handle the n8n plan call is used, exactly as before.
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(runner_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await at_state(handle, PLAN_GATE)
        assert view.gate["plan_md"] == "## Plan\n1. Do it"
        assert view.own_claude_token is False
        await handle.cancel()
    assert len(calls(n8n, "llm-plan")) == 1 and runner.started == []

    # With a handle the plan is a runner job of kind plan, and n8n is not asked.
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(runner_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", secret_handle="h-1", claude_model="opus"),
            id="run-HOOK-102-bbbbbbbb",
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        assert view.gate["plan_md"] == "## Session plan"
        assert view.own_claude_token is True
        await handle.cancel()
    assert calls(n8n, "llm-plan") == []
    (job,) = runner.started
    assert job["kind"] == "plan" and job["secret_handle"] == "h-1"
    assert job["claude_model"] == "opus" and job["repo"]["base"] == "main"


def sequence(*answers):
    """A port result that answers each call with the next item and then keeps the last one."""
    items = list(answers)
    return lambda payload: items.pop(0) if len(items) > 1 else items[0]


async def start_with_ci(env, **ci):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run,
        RunInput(
            "HOOK-102", "200k", **{"ci_poll_s": 5, "ci_wait_s": 60, "ci_fix_attempts": 2, **ci}
        ),
        id=RUN_ID,
        task_queue=QUEUE,
    )


async def test_a_green_ci_goes_on_to_the_review_gate(skip_env, n8n_results, job_result):
    n8n_results["codehost-get-mr"] = sequence(
        {"state": "open", "ci": "pending"}, {"state": "open", "ci": "passing"}
    )
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start_with_ci(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await at_state(handle, MR_GATE)
        assert [s.step for s in view.steps if s.step == Step.watch_ci] == [Step.watch_ci]
        assert next(s for s in view.steps if s.step == Step.watch_ci).status == StepStatus.done
        assert (
            len(runner.started) == 1
        )  # without a handle the plan is no job, so this is implement only
        await handle.cancel()


async def test_a_run_with_no_ci_goes_straight_to_the_review_gate(skip_env, n8n_results, job_result):
    n8n_results["codehost-get-mr"] = {"state": "open"}
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start_with_ci(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        assert len(calls(n8n, "codehost-get-mr")) == 1
        await handle.cancel()


async def test_a_failing_ci_is_fixed_by_one_fix_job_and_then_passes(
    skip_env, n8n_results, job_result
):
    n8n_results["codehost-get-mr"] = sequence(
        {
            "state": "open",
            "ci": "failing",
            "checks": [
                {"name": "lint", "state": "failing", "summary": "E501 line too long in app.py:12"},
                {"name": "unit", "state": "failing"},
                {"name": "build", "state": "passing", "summary": "built fine"},
            ],
        },
        {"state": "open", "ci": "passing"},
    )
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start_with_ci(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await at_state(handle, MR_GATE)
        assert len(runner.started) == 2
        feedback = runner.started[1]["feedback"]
        assert "CI failed on lint, unit" in feedback
        assert "lint: E501 line too long in app.py:12" in feedback
        assert "built fine" not in feedback
        watch = [s for s in view.steps if s.step == Step.watch_ci]
        assert [s.status for s in watch] == [StepStatus.done, StepStatus.done]
        assert watch[0].detail["ci"] == "failing" and watch[0].detail["fix_attempts"] == 1
        await handle.cancel()


async def test_a_ci_that_keeps_failing_ends_the_run_failed_after_the_attempts(
    skip_env, n8n_results, job_result
):
    n8n_results["codehost-get-mr"] = {"state": "open", "ci": "failing"}
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start_with_ci(skip_env, ci_fix_attempts=1)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await failed_view(skip_env, handle)
        assert view.error["step"] == "watch_ci"
        assert "still failing" in view.error["message"]
        assert len(runner.started) == 2  # the first implement and one fix
        await handle.cancel()


async def test_a_ci_that_never_finishes_fails_the_step(skip_env, n8n_results, job_result):
    n8n_results["codehost-get-mr"] = {"state": "open", "ci": "pending"}
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start_with_ci(skip_env, ci_poll_s=5, ci_wait_s=12)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        view = await failed_view(skip_env, handle)
        assert view.error == {"step": "watch_ci", "message": "CI did not finish"}
        await handle.cancel()


async def test_restart_after_exhausted_attempts_gives_a_fresh_set(
    skip_env, n8n_results, job_result
):
    ci = {"state": "open", "ci": "failing"}
    n8n_results["codehost-get-mr"] = lambda payload: ci
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start_with_ci(skip_env, ci_fix_attempts=1)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await failed_view(skip_env, handle)
        assert len(runner.started) == 2

        await act(handle, "restart")
        await skip_env.sleep(timedelta(seconds=30))
        # The CI is still failing, so a fresh set of attempts runs one more fix before failing again.
        await failed_view(skip_env, handle)
        assert len(runner.started) == 3
        await handle.cancel()


async def test_the_view_carries_the_pipeline_the_run_started_with(
    skip_env, n8n_results, job_result
):
    pipeline = {"id": "default", "name": "Ticket to merge request", "steps": [{"type": "plan"}]}
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", pipeline=pipeline),
            id="run-HOOK-102-cccccccc",
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        assert view.pipeline == pipeline
        await handle.cancel()

    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), FakeRunner(job_result)):
        handle = await start(skip_env)
        assert (await at_state(handle, PLAN_GATE)).pipeline is None
        await handle.cancel()


async def test_the_effort_reaches_the_runner_job_and_the_step_detail(
    skip_env, n8n_results, job_result
):
    def runner_result(job):
        return {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {
                "input_tokens": 10,
                "output_tokens": 5,
                "requests": 2,
                "model": "claude",
                "effort": "high",
            },
            "plan": {"outcome": "plan", "plan_md": "## Session plan", "confidence": "high"},
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(runner_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", secret_handle="h-1", claude_effort="high"),
            id="run-HOOK-102-dddddddd",
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        assert view.steps[1].detail["effort"] == "high"
        await handle.cancel()
    (job,) = runner.started
    assert job["claude_effort"] == "high"


async def test_the_run_token_handle_is_revoked_when_the_run_ends(skip_env, n8n_results):
    from temporalio import activity

    revoked = []

    class Recording(Activities):
        @activity.defn(name="revoke_secret")
        async def revoke_secret(self, handle: str) -> bool:
            revoked.append(handle)
            return True

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(
        lambda job: {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {"input_tokens": 10, "output_tokens": 5, "requests": 2, "model": "claude"},
            "plan": {"outcome": "plan", "plan_md": "## Session plan", "confidence": "high"},
        }
    )
    acts = Recording(n8n, n8n, n8n, runner, poll_interval_s=0)
    async with build_worker(skip_env.client, acts, QUEUE):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", secret_handle="h-9", claude_model="opus"),
            id="run-HOOK-102-cccccccc",
            task_queue=QUEUE,
        )
        await at_state(handle, PLAN_GATE)
        assert revoked == []
        await handle.execute_update(TicketToMrWorkflow.act, args=["cancel", None])
        await handle.result()
    assert revoked == ["h-9"]


async def test_the_owner_label_is_on_the_run_view(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", owner="ando"),
            id="run-HOOK-102-cccccccc",
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        assert view.owner == "ando"
        await handle.cancel()


async def test_a_preflight_step_runs_before_the_plan_and_a_failure_stops_the_run(
    skip_env, n8n_results, job_result
):
    failing = {
        "outcome": "failed",
        "branch": "agent/x",
        "commit_count": 0,
        "files_changed": [],
        "usage": {},
        "failure": {"reason": "harness_error", "message": "Preflight failed:\nFAIL  no kubeconfig"},
    }

    def runner_result(job):
        return failing if job["kind"] == "preflight" else job_result(job)

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(runner_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", secret_handle="h-1", preflight=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, RunState.FAILED)
    row = next(r for r in view.steps if r.step == "preflight")
    assert row.status == "failed" and "no kubeconfig" in row.last_error
    assert [j["kind"] for j in runner.started] == ["preflight"]
    assert calls(n8n, "llm-plan") == []


async def test_a_passing_preflight_goes_on_to_the_plan(skip_env, n8n_results, job_result):
    def runner_result(job):
        if job["kind"] == "preflight":
            return {**job_result({**job, "feedback": None}), "summary": "PREFLIGHT OK"}
        return {
            **job_result(job),
            "plan": {"outcome": "plan", "plan_md": "## Session plan", "confidence": "high"},
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(runner_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", secret_handle="h-1", preflight=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()
    assert [r.step for r in view.steps][:3] == ["fetch_ticket", "preflight", "plan"]
    assert [j["kind"] for j in runner.started][:2] == ["preflight", "plan"]
    assert runner.started[0]["limits"]["timeout_s"] == 120


TARGET = {"id": "mono", "project": "g/mono", "workdir": ""}


async def test_a_prepare_step_pins_the_commit_after_the_ticket_and_records_it_in_run_json(
    skip_env, n8n_results, job_result, monkeypatch
):
    monkeypatch.setenv("SFCT_ENGINE_VERSION", "1.2.3")
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    runner.pins["mono"] = {"base_sha": "abc1234def5678", "ref": "refs/heads/main"}
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, prepare=True, mirror_max_age_h=6.0),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()
    assert [r.step for r in view.steps][:3] == ["fetch_ticket", "prepare", "plan"]
    assert runner.prepared == [(RUN_ID, "mono", 6.0)]
    pinned = json.loads(runner.stored[RUN_ID]["run.json"]["content"])
    assert pinned["base_sha"] == "abc1234def5678" and pinned["target"] == "mono"
    assert pinned["engine_version"] == "1.2.3"


async def test_a_stale_mirror_fails_the_run_at_prepare_with_the_sync_instruction(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    runner.error = IntegrationError(
        409, "the mirror sync is 30 hours old. Run the mirror sync", False
    )
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, prepare=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, RunState.FAILED)
    row = next(r for r in view.steps if r.step == "prepare")
    assert row.status == "failed" and "Run the mirror sync" in row.last_error
    assert calls(n8n, "llm-plan") == []


async def test_a_run_without_the_prepare_flag_never_calls_prepare(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()
    assert "prepare" not in [r.step for r in view.steps]
    assert runner.prepared == []


async def test_the_pin_is_never_moved_by_a_retry_or_a_later_prepare():
    runner = FakeRunner()
    runner.pins["mono"] = {"base_sha": "1111111aaaaaaa"}
    acts = Activities(None, None, None, runner, artifact_key="k")

    first = await acts.prepare(RUN_ID, TARGET, 24.0)
    runner.pins["mono"] = {"base_sha": "2222222bbbbbbb"}
    again = await acts.prepare(RUN_ID, TARGET, 24.0)

    assert first["base_sha"] == again["base_sha"] == "1111111aaaaaaa"
    assert len(runner.prepared) == 1


async def test_a_target_without_a_mirror_pins_nothing_and_does_not_write_run_json():
    runner = FakeRunner()
    runner.pins["mono"] = {"skipped": "the target has no mirror"}
    acts = Activities(None, None, None, runner, artifact_key="k")

    assert (await acts.prepare(RUN_ID, TARGET, 24.0)) == {"skipped": "the target has no mirror"}
    assert RUN_ID not in runner.stored


INVESTIGATION_GATE = RunState.AWAITING_INVESTIGATION_APPROVAL


def investigating(job_result):
    """A runner that answers an investigate job with a stored artifact and every other job as `job_result` does."""

    def make(job: dict) -> dict:
        if job["kind"] != "investigate":
            return job_result(job)
        n = int(job["job_id"].rsplit("-", 1)[1])
        return {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {"input_tokens": 500, "output_tokens": 300, "requests": 1, "model": "m"},
            "artifact": {"name": "investigation.md", "version": n, "sha256": f"sha{n}", "head": {}},
        }

    return make


async def start_investigating(env, **over):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run,
        RunInput("HOOK-102", "200k", target=TARGET, investigate=True, **over),
        id=RUN_ID,
        task_queue=QUEUE,
    )


async def test_an_investigation_stops_at_its_own_gate_before_the_plan(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(investigating(job_result))
    runner.stored[RUN_ID] = {"run.json": {"content": '{"base_sha": "abc1234def5678"}'}}
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        view = await at_state(handle, INVESTIGATION_GATE)
        assert view.gate == {
            "kind": "investigation",
            "artifact": {"name": "investigation.md", "version": 1, "sha256": "sha1", "head": {}},
            "reworks_left": 3,
        }
        assert view.current_step == Step.approve_investigation
        assert [r.step for r in view.steps] == [
            "fetch_ticket",
            "investigate",
            "approve_investigation",
        ]
        assert await act(handle, "approve_investigation") == {"state": "RUNNING"}
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()

    (job,) = [j for j in runner.started if j["kind"] == "investigate"]
    assert job["base_sha"] == "abc1234def5678" and job["feedback"] is None
    assert [r.step for r in view.steps][:5] == [
        "fetch_ticket",
        "investigate",
        "approve_investigation",
        "plan",
        "approve_plan",
    ]
    assert view.budget.phases["plan"].spent > 0


async def test_every_harness_session_row_carries_its_job_id_for_the_tool_call_list(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(investigating(job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        await at_state(handle, INVESTIGATION_GATE)
        await act(handle, "approve_investigation")
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()

    by_step = {r.step: (r.detail or {}).get("job_id") for r in view.steps}
    assert by_step[Step.investigate] == f"{RUN_ID}-investigate-1"
    # The plan here is a gateway call without a run token, so it has no session to trace.
    assert by_step[Step.plan] is None


async def test_feedback_reruns_the_investigation_and_is_stored_as_feedback(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(investigating(job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        await at_state(handle, INVESTIGATION_GATE)
        await act(handle, "request_changes", {"feedback": "Look at retries.", "size": "large"})
        view = await at_state(handle, INVESTIGATION_GATE)
        await handle.cancel()

    assert view.gate["artifact"]["version"] == 2 and view.gate["reworks_left"] == 2
    jobs = [j for j in runner.started if j["kind"] == "investigate"]
    assert [j["feedback"] for j in jobs] == [None, "Look at retries."]
    assert jobs[0]["job_id"] != jobs[1]["job_id"]
    (put,) = [p for p in runner.puts if p["name"] == "feedback.json"]
    assert json.loads(put["content"]) == {
        "gate": "investigation",
        "text": "Look at retries.",
        "size": "large",
    }
    assert put["key"] == "artifact-key"


async def test_a_cancel_while_the_investigation_feedback_is_stored_ends_the_run(
    local_env, n8n_results, job_result
):
    """An activity the flow awaits outside a step row, such as storing a person's feedback, met a cancel as its own
    cancelled error: the run failed with it instead of ending cancelled, and never put the ticket back to ready."""
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = _HeldPut(investigating(job_result), "feedback.json")
    async with worker(local_env, n8n, runner):
        handle = await start_investigating(local_env)
        await at_state(handle, INVESTIGATION_GATE)
        await act(handle, "request_changes", {"feedback": "Look at retries."})
        await runner.held.wait()
        assert await act(handle, "cancel") == {"state": "CANCELLED"}
        runner.release.set()
        status, view = await _end(handle)

    assert (status, view.state) == (WorkflowExecutionStatus.COMPLETED, RunState.CANCELLED)
    assert [r.step for r in view.steps] == ["fetch_ticket", "investigate", "approve_investigation"]
    assert [c["status"] for c in calls(n8n, "tracker-set-status")][-1] == "ready"


async def test_after_three_reworks_only_approve_or_cancel_remain(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(investigating(job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        for round_no in range(3):
            view = await at_state(handle, INVESTIGATION_GATE)
            assert view.gate["reworks_left"] == 3 - round_no
            await act(handle, "request_changes", {"feedback": f"again {round_no}"})
            await asyncio.sleep(0.1)
        view = await at_state(handle, INVESTIGATION_GATE)
        # The gate is the same state a moment ago, so wait for the fourth artifact.
        for _ in range(100):
            view = await view_of(handle)
            if view.state == INVESTIGATION_GATE and view.gate["artifact"]["version"] == 4:
                break
            await asyncio.sleep(0.05)
        assert view.gate["reworks_left"] == 0
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "request_changes", {"feedback": "once more"})
        assert update_error(excinfo).type == "invalid_state"
        await act(handle, "approve_investigation")
        await at_state(handle, PLAN_GATE)
        await handle.cancel()


async def test_an_unknown_size_is_refused_at_the_investigation_gate(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(investigating(job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        await at_state(handle, INVESTIGATION_GATE)
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "approve_investigation", {"size": "huge"})
        assert update_error(excinfo).type == "invalid_payload"
        assert (await view_of(handle)).state == INVESTIGATION_GATE
        await handle.cancel()


async def test_approving_with_a_size_records_it_and_plan_actions_do_not_apply(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(investigating(job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        await at_state(handle, INVESTIGATION_GATE)
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "approve_plan")
        assert update_error(excinfo).type == "invalid_state"
        await act(handle, "approve_investigation", {"size": "small"})
        await at_state(handle, PLAN_GATE)
        await handle.cancel()

    (put,) = [p for p in runner.puts if p["name"] == "feedback.json"]
    assert json.loads(put["content"]) == {"gate": "investigation", "text": "", "size": "small"}


DECISIONS_GATE = RunState.AWAITING_DECISIONS
SPEC_GATE = RunState.AWAITING_SPEC_APPROVAL


SPEC = (
    "---\nfactory:\n  domains: [backend]\n  profile: backend\n  hot_reload: false\n  needs: []\n"
    "  validation: unit tests\n---\n\n## Spec\n\nSign the body.\n"
)


def stored_spec(runner, content: str = SPEC):
    """The spec the shape job stored, which the spec gate reads back."""
    runner.stored[RUN_ID] = {"spec.md": {"name": "spec.md", "version": 1, "content": content}}


def shaping(job_result, opens: list[list[str]]):
    """A runner that answers each shape job with the next list of open decisions (the last one repeats)."""
    queue = list(opens)

    def make(job: dict) -> dict:
        if job.get("kind") != "shape":
            return job_result(job)
        n = int(job["job_id"].rsplit("-", 1)[1])
        open_ids = queue.pop(0) if len(queue) > 1 else queue[0]
        return {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {"input_tokens": 400, "output_tokens": 200, "requests": 1, "model": "m"},
            "artifacts": [
                {
                    "name": "decisions.json",
                    "version": n,
                    "sha256": f"d{n}",
                    "head": {"open": open_ids},
                },
                {"name": "spec.md", "version": n, "sha256": f"s{n}", "head": {}},
            ],
        }

    return make


async def start_shaping(env):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run,
        RunInput("HOOK-102", "200k", target=TARGET, shape=True),
        id=RUN_ID,
        task_queue=QUEUE,
    )


def shape_jobs(runner):
    return [j for j in runner.started if j.get("kind") == "shape"]


def answers_puts(runner):
    return [json.loads(p["content"]) for p in runner.puts if p["name"] == "answers.json"]


async def reach(handle, state, version=None):
    """The view once the run is at `state` with the decisions or spec at `version`, since a gate repeats."""
    for _ in range(200):
        view = await view_of(handle)
        if view.state == state and (
            version is None or view.gate["artifacts"][0]["version"] == version
        ):
            return view
        await asyncio.sleep(0.05)
    raise AssertionError(f"run never reached {state} v{version}, last {view.state}")


async def test_a_round_of_decisions_is_answered_then_the_spec_is_approved(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [["d1", "d2"], []]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        view = await reach(handle, DECISIONS_GATE)
        assert view.gate == {
            "kind": "decisions",
            "round": 1,
            "rounds_left": 3,
            "open": ["d1", "d2"],
            "artifacts": [
                {"name": "decisions.json", "version": 1, "sha256": "d1"},
                {"name": "spec.md", "version": 1, "sha256": "s1"},
            ],
        }
        assert [r.step for r in view.steps] == ["fetch_ticket", "shape", "answer_decisions"]
        await act(
            handle,
            "answer_decisions",
            {
                "answers": [
                    {"decision_id": "d1", "option_id": "b"},
                    {
                        "decision_id": "d2",
                        "text": "Use the header X-Sig",
                        "kept_recommendation": False,
                    },
                ]
            },
        )
        view = await reach(handle, SPEC_GATE)
        assert view.gate["kind"] == "spec" and view.gate["open"] == []
        assert view.gate["revisions_left"] == 3 and view.gate["artifacts"][0]["version"] == 2
        await act(handle, "approve_spec")
        await at_state(handle, MR_GATE)
        await handle.cancel()

    (put,) = answers_puts(runner)
    assert put["round"] == 1
    assert put["answers"][0] == {
        "decision_id": "d1",
        "option_id": "b",
        "text": None,
        "kept_recommendation": False,
        "answered_by": "person",
    }
    assert put["answers"][1]["text"] == "Use the header X-Sig"
    assert [j["revise"] for j in shape_jobs(runner)] == [False, False]


async def test_a_decision_nobody_answered_stays_open_into_the_next_round(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [["d1", "d2"], ["d2"], []]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        await reach(handle, DECISIONS_GATE, 1)
        await act(
            handle, "answer_decisions", {"answers": [{"decision_id": "d1", "option_id": "a"}]}
        )
        view = await reach(handle, DECISIONS_GATE, 2)
        assert (
            view.gate["open"] == ["d2"]
            and view.gate["round"] == 2
            and view.gate["rounds_left"] == 2
        )
        await handle.cancel()


async def test_answers_must_name_open_decisions_and_say_something(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [["d1", "d2"]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        await reach(handle, DECISIONS_GATE)
        for bad in (
            {},
            {"answers": []},
            {"answers": [{"decision_id": "d9", "option_id": "a"}]},
            {"answers": [{"decision_id": "d1"}]},
            {"answers": [{"decision_id": "d1", "text": "  "}]},
            {
                "answers": [
                    {"decision_id": "d1", "option_id": "a"},
                    {"decision_id": "d1", "option_id": "b"},
                ]
            },
        ):
            with pytest.raises(WorkflowUpdateFailedError) as excinfo:
                await act(handle, "answer_decisions", bad)
            assert update_error(excinfo).type == "invalid_payload"
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "approve_spec")
        assert update_error(excinfo).type == "invalid_state"
        assert (await view_of(handle)).state == DECISIONS_GATE
        await handle.cancel()
    assert answers_puts(runner) == []


async def test_after_three_rounds_the_spec_gate_opens_even_with_decisions_still_open(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [["d1"]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        for round_no in range(1, 4):
            view = await reach(handle, DECISIONS_GATE, round_no)
            assert view.gate["rounds_left"] == 4 - round_no
            await act(
                handle, "answer_decisions", {"answers": [{"decision_id": "d1", "option_id": "a"}]}
            )
        view = await reach(handle, SPEC_GATE, 4)
        assert view.gate["open"] == ["d1"]
        await handle.cancel()
    assert len(answers_puts(runner)) == 3


async def test_sending_the_spec_back_revises_it_and_opens_no_new_round(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        await reach(handle, SPEC_GATE, 1)
        await act(handle, "request_changes", {"feedback": "Add a rollback section."})
        view = await reach(handle, SPEC_GATE, 2)
        assert view.gate["revisions_left"] == 2
        await handle.cancel()

    assert [j["revise"] for j in shape_jobs(runner)] == [False, True]
    (put,) = [p for p in runner.puts if p["name"] == "feedback.json"]
    assert json.loads(put["content"]) == {"gate": "spec", "text": "Add a rollback section."}


async def test_reopening_a_decision_at_the_spec_gate_asks_it_again_in_the_next_round(
    skip_env, n8n_results, job_result
):
    """Speccing story 5: Reopen moves a closed decision into the next round, and a decision the spec does not hold
    closed, such as a fact, is refused."""
    rounds = shaping(job_result, [[], ["d1"]])

    def make(job: dict) -> dict:
        done = rounds(job)
        if job.get("kind") == "shape":
            n = int(job["job_id"].rsplit("-", 1)[1])
            head = {
                "open": [] if n == 1 else ["d1"],
                "blocking": [],
                "version": n,
                "counts": {"asked": 0, "agent": 1, "fact": 0, "reopened": 0},
                "held": [],
                "reopenable": ["d1"] if n == 1 else [],
            }
            done["artifacts"].append(
                {"name": "spec.json", "version": n, "sha256": f"j{n}", "head": head}
            )
        return done

    runner = FakeRunner(make)
    stored_spec(runner)
    runner.stored[RUN_ID]["answers.json"] = {"version": 2, "content": "{}"}
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await start_shaping(skip_env)
        view = await reach(handle, SPEC_GATE, 1)
        assert view.gate["reopenable"] == ["d1"]
        with pytest.raises(WorkflowUpdateFailedError):
            await act(handle, "reopen_decisions", {"decisions": ["d9"]})
        await act(handle, "reopen_decisions", {"decisions": ["d1"]})
        view = await reach(handle, DECISIONS_GATE, 2)
        assert view.gate["open"] == ["d1"]
        await handle.cancel()

    (put,) = [p for p in runner.puts if p["name"] == "reopens.json"]
    assert json.loads(put["content"]) == {"decisions": ["d1"], "after_answers": 2}
    assert [j["revise"] for j in shape_jobs(runner)] == [False, False]


async def test_after_three_revisions_the_spec_can_only_be_approved(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        for n in range(1, 4):
            await reach(handle, SPEC_GATE, n)
            await act(handle, "request_changes", {"feedback": f"again {n}"})
        view = await reach(handle, SPEC_GATE, 4)
        assert view.gate["revisions_left"] == 0
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "request_changes", {"feedback": "once more"})
        assert update_error(excinfo).type == "invalid_state"
        await act(handle, "approve_spec")
        await at_state(handle, MR_GATE)
        await handle.cancel()


async def test_a_run_cancelled_at_the_decisions_gate_stops_there(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [["d1"]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        await reach(handle, DECISIONS_GATE)
        await act(handle, "cancel")
        view = await at_state(handle, RunState.CANCELLED)

    assert view.gate is None and answers_puts(runner) == []


def implement_plans(runner):
    return [j["plan_md"] for j in runner.started if j.get("kind", "implement") == "implement"]


async def test_the_approved_spec_is_the_plan_and_no_plan_step_runs(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await start_shaping(skip_env)
        await reach(handle, SPEC_GATE)
        await act(handle, "approve_spec")
        view = await at_state(handle, MR_GATE)
        await handle.cancel()

    assert implement_plans(runner) == ["## Spec\n\nSign the body."]
    steps = [r.step for r in view.steps]
    assert "plan" not in steps and "approve_plan" not in steps
    assert calls(n8n, "llm-plan") == []


async def test_an_unknown_need_blocks_approval_and_an_unknown_domain_only_warns(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(
        runner,
        SPEC.replace("[backend]", "[backend, quantum]").replace("needs: []", "needs: [crane]"),
    )
    registry = Registry(frozenset({"backend", "ui"}), frozenset())
    async with worker(skip_env, n8n, runner, registry=registry):
        handle = await start_shaping(skip_env)
        view = await reach(handle, SPEC_GATE)
        assert view.gate["problems"] == ["unknown need crane; the workspace declares none"]
        assert view.gate["warnings"] == [
            "domain quantum is not in the workspace registry (declares backend, ui); "
            "add it to domains.yaml to track overlaps by name"
        ]
        with pytest.raises(WorkflowUpdateFailedError) as excinfo:
            await act(handle, "approve_spec")
        assert update_error(excinfo).type == "invalid_payload"
        assert (await view_of(handle)).state == SPEC_GATE
        await act(handle, "request_changes", {"feedback": "Fix the names."})
        await reach(handle, SPEC_GATE, 2)
        await handle.cancel()

    (put,) = [p for p in runner.puts if p["name"] == "feedback.json"]
    text = json.loads(put["content"])["text"]
    assert (
        text.startswith("Fix the names.") and "unknown need crane" in text and "quantum" not in text
    )


async def test_an_unknown_domain_alone_does_not_block_approval(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner, SPEC.replace("[backend]", "[quantum]"))
    registry = Registry(frozenset({"backend"}), frozenset())
    async with worker(skip_env, n8n, runner, registry=registry):
        handle = await start_shaping(skip_env)
        view = await reach(handle, SPEC_GATE)
        assert view.gate["problems"] == [] and len(view.gate["warnings"]) == 1
        await act(handle, "approve_spec")
        await handle.cancel()


async def test_a_check_recorded_without_warnings_still_reaches_the_gate(
    skip_env, n8n_results, job_result
):
    from temporalio import activity

    class Legacy(Activities):
        @activity.defn(name="check_spec")
        async def check_spec(self, run_id: str, version: int) -> dict:
            result = await super().check_spec(run_id, version)
            del result["warnings"]
            return result

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    acts = Legacy(n8n, n8n, n8n, runner, poll_interval_s=0, artifact_key="artifact-key")
    async with build_worker(skip_env.client, acts, QUEUE):
        handle = await start_shaping(skip_env)
        view = await reach(handle, SPEC_GATE)
        await handle.cancel()

    assert view.gate["warnings"] == []


async def test_a_spec_with_declared_values_has_no_problems(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    registry = Registry(frozenset({"backend"}), frozenset())
    async with worker(skip_env, n8n, runner, registry=registry):
        handle = await start_shaping(skip_env)
        view = await reach(handle, SPEC_GATE)
        await handle.cancel()

    assert (
        view.gate["problems"] == [] and view.gate["warnings"] == [] and view.gate["overlaps"] == []
    )


async def test_another_run_in_the_same_domain_is_a_warning_and_approval_still_works(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    others = [
        {"run_id": "run-OTHER-1", "domains": ["backend", "ui"]},
        {"run_id": "run-OTHER-2", "domains": ["docs"]},
    ]
    async with worker(skip_env, n8n, runner, in_flight=lambda run_id: others):
        handle = await start_shaping(skip_env)
        view = await reach(handle, SPEC_GATE)
        assert view.gate["overlaps"] == [{"run_id": "run-OTHER-1", "domains": ["backend"]}]
        await act(handle, "approve_spec")
        await at_state(handle, MR_GATE)
        await handle.cancel()


def run_records(runner):
    return [json.loads(p["content"]) for p in runner.puts if p["name"] == "run.json"]


async def test_a_completed_run_writes_its_record_with_the_steps_and_gate_actions(
    skip_env, n8n_results, job_result, monkeypatch
):
    monkeypatch.setenv("SFCT_ENGINE_VERSION", "1.2.3")
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    record = run_records(runner)[-1]
    assert record["outcome"] == "COMPLETED"
    assert record["engine_version"] == "1.2.3"
    assert record["run_id"] == RUN_ID
    assert record["ticket"]["key"] == "HOOK-102"
    assert record["ticket"]["title"].startswith("Sign webhook")
    assert "body" not in record["ticket"]
    assert [s["step"] for s in record["steps"]][:3] == ["fetch_ticket", "plan", "approve_plan"]
    assert [g["action"] for g in record["gate_actions"]] == ["approve_plan", "approve_mr"]
    assert record["tokens"] > 0


def causes(record):
    """The rerun rows of a record: the rows a person's text, the engine's CI text or answers started."""
    return [
        (r["step"], r["feedback"], r["answers"])
        for r in record["steps"]
        if r["feedback"] or r["answers"]
    ]


async def test_a_run_record_keeps_a_plan_send_backs_text_and_a_question_rounds_answers(
    skip_env, n8n_results, job_result
):
    """Metrics story 11: run.json is the lasting copy of what started each loop."""
    asking_model(n8n_results, rounds=1)
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        first = await at_state(handle, ANSWER_GATE)
        await act(handle, "answer", answers_for(first, "eur"))
        await at_state(handle, PLAN_GATE)
        await act(handle, "reject_plan", {"feedback": "Split the work in two steps."})
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    found = causes(run_records(runner)[-1])
    plan_answers = [a for step, _, a in found if step == "plan" and a]
    assert plan_answers
    assert [a["answer"] for a in plan_answers[0]] == ["eur q1", "eur q2"]
    assert ("plan", "Split the work in two steps.") in [(s, f) for s, f, _ in found]


async def test_a_run_record_keeps_the_ci_text_that_started_a_fix(skip_env, n8n_results, job_result):
    n8n_results["codehost-get-mr"] = sequence(
        {
            "state": "open",
            "ci": "failing",
            "checks": [{"name": "lint", "state": "failing", "summary": "E501 line too long"}],
        },
        {"state": "open", "ci": "passing"},
    )
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start_with_ci(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    (_, feedback, _) = [c for c in causes(run_records(runner)[-1]) if c[0] == "implement"][0]
    assert "CI failed on lint" in feedback and "lint: E501 line too long" in feedback


async def test_a_spec_send_back_puts_its_feedback_on_the_rerun_shape_row(
    skip_env, n8n_results, job_result
):
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await start_shaping(skip_env)
        await reach(handle, SPEC_GATE, 1)
        await act(handle, "request_changes", {"feedback": "Add a rollback section."})
        view = await reach(handle, SPEC_GATE, 2)
        await handle.cancel()

    shapes = [s for s in view.steps if s.step == Step.shape]
    assert [s.feedback for s in shapes] == [None, "Add a rollback section."]


BUILD_A = {"layer": "agent-lab", "commit": "a" * 40, "inventory": {"agents": ["worker"]}}
BUILD_B = {"layer": "agent-lab", "commit": "b" * 40, "inventory": {"agents": ["worker"]}}


async def test_a_run_record_names_the_workspace_of_the_first_job_and_each_steps_agent(
    skip_env, n8n_results, job_result
):
    """The ask: loops and tool use grouped per project workspace, so a run records its layer and commit."""
    pipeline = {
        "id": "default",
        "name": "Ticket to merge request",
        "steps": [
            {"type": "fetch_ticket", "agent": ""},
            {"type": "plan", "agent": "worker"},
            {"type": "approve_plan", "agent": ""},
            {"type": "implement", "agent": "worker"},
        ],
    }

    def result(job):
        return {**job_result(job), "workspace": BUILD_A}

    runner = FakeRunner(result)
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", pipeline=pipeline),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    record = run_records(runner)[-1]
    assert record["workspace"] == BUILD_A
    agents = {s["step"]: s["agent"] for s in record["steps"]}
    assert agents["implement"] == "worker"
    assert agents["approve_plan"] is None


async def test_a_later_job_in_another_build_keeps_its_build_on_its_own_row_only(
    skip_env, n8n_results, job_result
):
    def result(job):
        return {**job_result(job), "workspace": BUILD_B if job["feedback"] else BUILD_A}

    runner = FakeRunner(result)
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "request_changes", {"feedback": "missing tests"})
        view = await at_state(handle, MR_GATE)
        await handle.cancel()

    implements = [s for s in view.steps if s.step == Step.implement]
    assert [(s.detail or {}).get("workspace") for s in implements] == [None, BUILD_B]


async def test_a_run_whose_jobs_report_no_build_records_none(skip_env, n8n_results, job_result):
    runner = FakeRunner(job_result)
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    assert run_records(runner)[-1]["workspace"] is None


async def test_a_cancelled_run_writes_its_record(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "cancel")
        await handle.result()

    record = run_records(runner)[-1]
    assert record["outcome"] == "CANCELLED"
    assert [g["action"] for g in record["gate_actions"]] == []


async def test_a_failed_run_writes_its_record_while_it_waits_for_a_restart(skip_env, n8n_results):
    def failed(job):
        return {
            "outcome": "failed",
            "branch": job["repo"]["branch"],
            "usage": {"input_tokens": 5, "output_tokens": 5},
            "failure": {"reason": "no_changes", "message": "the harness changed nothing"},
            "commit_count": 0,
            "files_changed": [],
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(failed)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await failed_view(skip_env, handle)
        for _ in range(100):
            if run_records(runner):
                break
            await asyncio.sleep(0.05)

    record = run_records(runner)[-1]
    assert record["outcome"] == "FAILED"
    assert record["error"] == {"step": "implement", "message": "the harness changed nothing"}


async def test_a_run_record_holds_each_steps_start_duration_attempts_cost_and_error(
    skip_env, n8n_results
):
    """Metrics story 1 (#189): run.json holds what the metrics database indexes for every step row."""

    def failed(job):
        return {
            "outcome": "failed",
            "branch": job["repo"]["branch"],
            # No model named, so the tokens are priced as Sonnet's.
            "usage": {"input_tokens": 1_000, "output_tokens": 500},
            "failure": {
                "reason": "no_changes",
                "message": "the agent finished without changing any file",
            },
            "commit_count": 0,
            "files_changed": [],
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(failed)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, PLAN_GATE)
        await act(handle, "approve_plan")
        await failed_view(skip_env, handle)
        for _ in range(100):
            if run_records(runner):
                break
            await asyncio.sleep(0.05)

    record = run_records(runner)[-1]
    assert datetime.fromisoformat(record["recorded_at"])
    implement = next(r for r in record["steps"] if r["step"] == "implement")
    assert implement["status"] == "failed"
    assert implement["last_error"] == "the agent finished without changing any file"
    assert implement["attempts"] == 1
    assert implement["cost_usd"] == cost_usd(1_000, 500)
    assert implement["detail"]["input_tokens"] == 1_000
    for row in record["steps"]:
        assert datetime.fromisoformat(row["started_at"])
    assert all(r["duration_ms"] >= 0 for r in record["steps"] if r["status"] == "done")
    # The step costs add up to the run's, so a cost by step and a cost by run agree.
    assert round(sum(r["cost_usd"] for r in record["steps"]), 6) == record["cost_usd"]


async def test_a_cancel_while_a_failed_run_stores_its_record_ends_the_run(local_env):
    """A failed run stores its record as it starts to wait for a restart. A cancel taken during that write cancelled
    the write instead of the run, which then waited for a restart that could never come, open and holding its ticket."""
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    runner = _HeldPut(None, "run.json")
    async with worker(local_env, n8n, runner):
        handle = await start(local_env)
        await runner.held.wait()
        assert (await view_of(handle)).state == RunState.FAILED
        assert await act(handle, "cancel") == {"state": "CANCELLED"}
        runner.release.set()
        status, view = await _end(handle)

    assert (status, view.state) == (WorkflowExecutionStatus.COMPLETED, RunState.CANCELLED)
    assert run_records(runner)[-1]["outcome"] == "CANCELLED"
    assert [w["kind"] for w in view.warnings] == ["tracker_sync", "tracker_sync"]


# Counted from the usage `failing_investigation` reports, so the two change together.
INVESTIGATION_TOKENS = 500 + 300 + 200 // CACHE_READS_PER_TOKEN


def failing_investigation(job_result, failures: int):
    """An investigate job that fails after using tokens `failures` times, then succeeds."""
    seen = {"n": 0}

    def make(job: dict) -> dict:
        if job["kind"] != "investigate":
            return job_result(job)
        seen["n"] += 1
        usage = {
            "input_tokens": 500,
            "output_tokens": 300,
            "cache_read_tokens": 200,
            "requests": 2,
            "model": "sonnet",
        }
        if seen["n"] <= failures:
            return {
                "outcome": "failed",
                "failure": {"reason": "harness_error", "message": "the runner failed: boom"},
                "branch": job["repo"]["branch"],
                "commit_count": 0,
                "files_changed": [],
                "usage": usage,
                "turns": 4,
                "tool_calls": 7,
            }
        return {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": usage,
            "artifact": {"name": "investigation.md", "version": 1, "sha256": "s", "head": {}},
        }

    return make


async def test_a_failed_session_still_counts_the_usage_it_spent_and_a_retry_adds_to_it(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(failing_investigation(job_result, failures=1))
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        view = await failed_view(skip_env, handle)
        assert view.budget.spent_tokens == INVESTIGATION_TOKENS
        assert view.budget.phases["plan"].spent == INVESTIGATION_TOKENS
        assert view.budget.cost_usd > 0
        row = view.steps[-1]
        assert (row.step, row.status, row.tokens) == (
            Step.investigate,
            StepStatus.failed,
            INVESTIGATION_TOKENS,
        )
        assert row.cost_usd == view.budget.cost_usd
        assert row.detail["model"] == "sonnet"
        assert (row.detail["turns"], row.detail["tool_calls"]) == (4, 7)

        await act(handle, "restart")
        view = await at_state(handle, INVESTIGATION_GATE)
        await handle.cancel()

    assert view.budget.spent_tokens == 2 * INVESTIGATION_TOKENS
    assert view.budget.phases["plan"].spent == 2 * INVESTIGATION_TOKENS


async def test_a_failure_with_no_usage_spends_nothing(skip_env, n8n_results, job_result):
    def make(job: dict) -> dict:
        if job["kind"] != "investigate":
            return job_result(job)
        return {
            "outcome": "failed",
            "failure": {"reason": "git_failed", "message": "no clone"},
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {},
        }

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(make)
    async with worker(skip_env, n8n, runner):
        handle = await start_investigating(skip_env)
        view = await failed_view(skip_env, handle)

    assert view.budget.spent_tokens == 0 and view.steps[-1].tokens == 0


async def test_a_sonnet_alias_is_priced_in_the_budget(skip_env, n8n_results, job_result):
    def sonnet(job: dict) -> dict:
        result = job_result(job)
        result["usage"] = {**result["usage"], "model": "sonnet"}
        return result

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(sonnet)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        view = await approve_through(handle)

    assert view.budget.cost_usd > 0


# --- auto mode of the speccing session (Interactive speccing, piece 3) -------------------------------------------------


def shaping_with_spec(job_result, spec_content: str):
    """A runner whose shape jobs store decisions.json, spec.md and a spec.json whose head is read from `spec_content`."""
    from agent_runner.spec import check_spec_json

    spec = check_spec_json(spec_content)
    head = {
        "open": [d.id for d in spec.decisions if d.status == "open"],
        "blocking": spec.blocking(),
        "version": spec.version,
        "counts": spec.counts.model_dump(),
        "held": [],
    }

    def make(job: dict) -> dict:
        if job.get("kind") != "shape":
            return job_result(job)
        n = int(job["job_id"].rsplit("-", 1)[1])
        done = shaping(job_result, [head["open"]])(job)
        done["artifacts"].append(
            {"name": "spec.json", "version": n, "sha256": f"j{n}", "head": head}
        )
        return done

    return make


async def run_auto(env, runner, n8n_results, until):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(env, n8n, runner):
        handle = await env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, shape=True, auto_spec=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await until(handle)
        await handle.cancel()
        return view


async def test_auto_mode_accepts_a_spec_at_the_threshold_and_skips_both_gates(
    skip_env, n8n_results, job_result, auto_contract
):
    runner = FakeRunner(shaping_with_spec(job_result, auto_contract(cites=True)))
    runner.stored[RUN_ID] = {
        "spec.md": {"name": "spec.md", "version": 1, "content": SPEC},
        "spec.json": {"version": 1, "content": auto_contract(cites=True)},
    }

    async def to_merge_request_gate(handle):
        view = await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()
        return view

    view = await run_auto(skip_env, runner, n8n_results, to_merge_request_gate)

    assert view.state == MR_GATE
    assert "answer_decisions" not in [r.step for r in view.steps]
    assert "approve_spec" not in [r.step for r in view.steps]
    assert len(shape_jobs(runner)) == 1
    record = run_records(runner)[-1]
    assert record["decision_counts"] == {"asked": 2, "agent": 0, "fact": 0, "reopened": 0}
    assert record["auto"] == {
        "confidence": 1.0,
        "threshold": 0.8,
        "turns": 1,
        "accepted": True,
        "handed_off": False,
    }


async def test_auto_mode_below_the_threshold_hands_the_spec_to_a_person_after_three_turns(
    skip_env, n8n_results, job_result, auto_contract
):
    runner = FakeRunner(shaping_with_spec(job_result, auto_contract(cites=False)))
    runner.stored[RUN_ID] = {"spec.md": {"name": "spec.md", "version": 1, "content": SPEC}}
    runner.stored[RUN_ID]["spec.json"] = {"version": 1, "content": auto_contract(cites=False)}

    view = await run_auto(skip_env, runner, n8n_results, lambda h: reach(h, DECISIONS_GATE))

    assert view.state == DECISIONS_GATE and view.gate["open"] == ["d1", "d2"]
    # Three review turns, each followed by a round that folds the agent's answers in, then the person's round.
    assert len(shape_jobs(runner)) == 4
    assert [a["answered_by"] for p in answers_puts(runner) for a in p["answers"]] == [
        "agent",
        "agent",
        "agent",
    ]


# --- spec templates (Interactive speccing, piece 4) -------------------------------------------------------------------


async def test_the_shape_session_follows_the_template_the_run_started_with_and_the_record_keeps_it(
    skip_env, n8n_results, job_result, auto_contract
):
    """The ask: a run keeps the spec template chosen at Start; the shaping session reads it."""
    pipeline = {
        "id": "shaped",
        "name": "Shape, then ticket to merge request",
        "spec_template": "superpowers",
        "steps": [{"type": "fetch_ticket"}, {"type": "shape"}, {"type": "approve_spec"}],
    }
    runner = FakeRunner(shaping_with_spec(job_result, auto_contract(cites=True)))
    runner.stored[RUN_ID] = {
        "spec.md": {"name": "spec.md", "version": 1, "content": SPEC},
        "spec.json": {"version": 1, "content": auto_contract(cites=True)},
    }
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput(
                "HOOK-102", "200k", target=TARGET, shape=True, auto_spec=True, pipeline=pipeline
            ),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    assert [j["spec_template"] for j in shape_jobs(runner)] == ["superpowers"]
    assert run_records(runner)[-1]["spec_template"] == "superpowers"


async def test_a_note_on_a_figure_goes_with_the_round_and_a_note_on_an_unknown_figure_is_refused(
    skip_env, n8n_results, job_result
):
    """Speccing story 7: a person's words on a selected figure are stored with the round's answers, a round may be
    only notes, and a note on a figure the spec does not hold is refused."""
    rounds = shaping(job_result, [["d1"], []])

    def make(job: dict) -> dict:
        done = rounds(job)
        if job.get("kind") == "shape":
            n = int(job["job_id"].rsplit("-", 1)[1])
            head = {
                "open": ["d1"] if n == 1 else [],
                "blocking": [],
                "version": n,
                "counts": {"asked": 1, "agent": 0, "fact": 0, "reopened": 0},
                "held": [],
                "reopenable": [],
                "figures": ["flow"],
            }
            done["artifacts"].append(
                {"name": "spec.json", "version": n, "sha256": f"j{n}", "head": head}
            )
        return done

    runner = FakeRunner(make)
    stored_spec(runner)
    async with worker(skip_env, FakeIntegrationClient(results=n8n_results), runner):
        handle = await start_shaping(skip_env)
        view = await reach(handle, DECISIONS_GATE)
        assert view.gate["figures"] == ["flow"]
        with pytest.raises(WorkflowUpdateFailedError):
            await act(
                handle,
                "answer_decisions",
                {"answers": [], "figure_notes": [{"figure_id": "nope", "text": "x"}]},
            )
        await act(
            handle,
            "answer_decisions",
            {"figure_notes": [{"figure_id": "flow", "text": " show the retry path "}]},
        )
        await reach(handle, SPEC_GATE)
        await handle.cancel()

    (put,) = answers_puts(runner)
    assert put["answers"] == []
    assert put["figure_notes"] == [{"figure_id": "flow", "text": "show the retry path"}]


# --- spec-only runs (Interactive speccing, story 9) -------------------------------------------------------------------

SPEC_ONLY = {
    "id": "spec-only",
    "name": "Spec only",
    "spec_template": "decision-cards",
    "destination": "spec-only",
    "steps": [
        {"type": "fetch_ticket"},
        {"type": "shape"},
        {"type": "answer_decisions"},
        {"type": "approve_spec"},
    ],
}
SAVED_RUN = "run-HOOK-102-bbbbbbbb"


def saved_run(runner, *, saved: bool = True, ticket: str = "HOOK-102", contract: str = ""):
    """What a finished spec-only run left in the artifact store."""
    record = {"ticket_id": ticket, "outcome": "completed", "run_id": SAVED_RUN}
    if saved:
        record["spec_saved"] = {"spec_md_version": 1, "comment_id": "c1"}
    runner.stored[SAVED_RUN] = {
        "run.json": {"name": "run.json", "version": 2, "content": json.dumps(record)},
        "spec.md": {"name": "spec.md", "version": 1, "content": SPEC},
    }
    if contract:
        runner.stored[SAVED_RUN]["spec.json"] = {"version": 1, "content": contract}


async def test_a_spec_only_run_ends_at_the_approved_spec_and_saves_it_on_the_ticket(
    skip_env, n8n_results, job_result
):
    """The ask: a spec-only run ends at the approved spec and saves it on the ticket, and writes no code."""
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(shaping(job_result, [[]]))
    stored_spec(runner)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, shape=True, pipeline=SPEC_ONLY),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        await reach(handle, SPEC_GATE)
        await act(handle, "approve_spec")
        view = await at_state(handle, RunState.COMPLETED)

    assert [j["spec_destination"] for j in shape_jobs(runner)] == ["spec-only"]
    assert [j for j in runner.started if j.get("kind", "implement") == "implement"] == []
    assert calls(n8n, "codehost-open-mr") == []
    (comment,) = calls(n8n, "tracker-comment")
    assert comment["marker"] == f"<!-- ticket-agent run={RUN_ID} kind=spec -->"
    assert f"run `{RUN_ID}`" in comment["body"] and "Sign the body." in comment["body"]
    assert view.result["spec_version"] == 1 and view.result["spec_saved"]["spec_md_version"] == 1
    # Nothing was built, so the ticket goes back to ready and not to done.
    assert calls(n8n, "tracker-set-status")[-1]["status"] == "ready"
    assert run_records(runner)[-1]["spec_saved"]["spec_md_version"] == 1


def answered_contract() -> str:
    """The spec of an invented retry-budget ticket whose one must-ask decision a person answered, saved by a spec-only run."""
    from agent_runner.spec import Option, Proposed, Ratings, SpecFactory
    from agent_runner.spec import build as build_spec

    spec = build_spec(
        [
            Proposed(
                id="d1",
                title="Where the retry budget lives",
                ratings=Ratings(impact=5, undo_cost=4, uncertainty=4),
                options=[
                    Option(id="a", label="In the workflow"),
                    Option(id="b", label="In config"),
                ],
                recommended="a",
                reason="Matches python/ticket_agent/workflows.py:41",
                touches=True,
                answer="b",
                answered_by="person",
            )
        ],
        version=1,
        parent=None,
        template="decision-cards",
        destination="spec-only",
        summary="Add a retry budget.",
        factory=SpecFactory(domains=["ticket-agent"], profile="backend", validation="unit tests"),
    )
    return spec.model_dump_json()


async def test_a_later_run_starts_from_the_saved_spec_and_skips_shaping_and_the_plan(
    skip_env, n8n_results, job_result
):
    """The ask: a later run from that ticket reads the saved spec and skips shape."""
    contract = json.loads(answered_contract())
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    saved_run(runner, contract=json.dumps(contract))
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput(
                "HOOK-102",
                "200k",
                target=TARGET,
                shape=True,
                pipeline={**SPEC_ONLY, "destination": "pipeline"},
                spec_from=SAVED_RUN,
            ),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, MR_GATE)
        await act(handle, "approve_mr")
        await handle.result()

    assert shape_jobs(runner) == []
    assert implement_plans(runner) and "Add a retry budget." in implement_plans(runner)[0]
    assert "plan" not in [r.step for r in view.steps]
    # The copy goes on into a pipeline, and the source run keeps its spec-only spec.
    copied = json.loads(runner.stored[RUN_ID]["spec.json"]["content"])
    assert copied["destination"] == "pipeline"
    assert (
        json.loads(runner.stored[SAVED_RUN]["spec.json"]["content"])["destination"] == "spec-only"
    )
    assert run_records(runner)[-1]["spec_from"] == SAVED_RUN


async def test_a_run_cannot_start_from_a_spec_the_source_run_never_saved(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    saved_run(runner, saved=False)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, shape=True, spec_from=SAVED_RUN),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await failed_view(skip_env, handle)

    assert shape_jobs(runner) == [] and "saved no spec" in view.steps[-1].last_error


# Intent: GitHub issue #176, a target's mr block decides the title and body start of the opened merge request.
MR_FORMAT = {
    "title": "{type}({context}): [#{number}] {title}",
    "body_prefix": "Closes #{number}.",
    "default_type": "fix",
    "default_context": "factory",
    "label_types": [],
    "contexts": [],
    "types": [],
}


async def test_a_run_with_an_mr_format_titles_and_opens_the_merge_request_by_it(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", mr_format=MR_FORMAT),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        await approve_through(handle)

    open_mr = calls(n8n, "codehost-open-mr")[0]
    assert open_mr["title"] == "fix(factory): [#102] Sign webhook payloads with HMAC-SHA256"
    assert open_mr["body"].startswith("Closes #102.\n\nTicket:")


def baselining(job_result, head):
    """A runner that answers a baseline job with a stored `baseline.json` whose head is `head`."""

    def result(job):
        if job["kind"] != "baseline":
            return job_result(job)
        artifact = {"name": "baseline.json", "version": 1, "sha256": "0" * 64, "head": head}
        return {
            "outcome": "done",
            "branch": job["repo"]["branch"],
            "commit_count": 0,
            "files_changed": [],
            "usage": {},
            "artifact": artifact,
            "artifacts": [artifact],
        }

    return result


# Intent (issue #174): a run records a baseline of its pinned base commit before any model step, and the person sees
# at the plan gate how many checks were already red.
async def test_a_baseline_runs_at_the_pinned_commit_before_any_model_step_and_is_shown_at_the_plan_gate(
    skip_env, n8n_results, job_result
):
    head = {"status": "complete", "red": 2, "total": 5, "reused": False, "failing": ["make lint"]}
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(baselining(job_result, head))
    runner.pins["mono"] = {"base_sha": "abc1234def5678", "ref": "refs/heads/main"}
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, prepare=True, baseline=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()
    assert [r.step for r in view.steps][:4] == ["fetch_ticket", "prepare", "baseline", "plan"]
    assert [j["kind"] for j in runner.started] == ["baseline"]
    assert runner.started[0]["base_sha"] == "abc1234def5678"
    assert view.gate["baseline"]["red"] == 2 and view.gate["baseline"]["total"] == 5


async def test_a_run_with_nothing_to_baseline_says_so_at_the_plan_gate_and_goes_on(
    skip_env, n8n_results, job_result
):
    def result(job):
        if job["kind"] == "baseline":
            return {
                "outcome": "done",
                "branch": "agent/x",
                "commit_count": 0,
                "files_changed": [],
                "usage": {},
                "summary": "no commands",
            }
        return job_result(job)

    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, prepare=True, baseline=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()
    assert view.gate["baseline"]["status"] == "none"


async def test_a_run_without_the_baseline_flag_starts_no_baseline_job_and_its_gate_has_no_baseline(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, prepare=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, PLAN_GATE)
        await handle.cancel()
    assert "baseline" not in [r.step for r in view.steps]
    assert "baseline" not in view.gate
    assert all(j["kind"] != "baseline" for j in runner.started)


async def test_a_target_that_requires_a_green_base_fails_the_run_on_a_red_one(
    skip_env, n8n_results, job_result, tmp_path, monkeypatch
):
    registry = tmp_path / "targets.yaml"
    registry.write_text(
        "default: mono\ntargets:\n  - {id: mono, name: Mono, kind: real, project: g/mono,"
        " verify: [make test], baseline: {require_green: true}}\n"
    )
    monkeypatch.setenv("SFCT_TARGETS_FILE", str(registry))
    head = {
        "status": "complete",
        "red": 1,
        "total": 1,
        "reused": False,
        "failing": ["make test"],
        "require_green": True,
    }
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(baselining(job_result, head))
    runner.pins["mono"] = {"base_sha": "abc1234def5678"}
    async with worker(skip_env, n8n, runner):
        handle = await skip_env.client.start_workflow(
            TicketToMrWorkflow.run,
            RunInput("HOOK-102", "200k", target=TARGET, prepare=True, baseline=True),
            id=RUN_ID,
            task_queue=QUEUE,
        )
        view = await at_state(handle, RunState.FAILED)
    row = next(r for r in view.steps if r.step == "baseline")
    assert row.status == "failed" and "requires a green base" in row.last_error
    assert [j["kind"] for j in runner.started] == ["baseline"]
