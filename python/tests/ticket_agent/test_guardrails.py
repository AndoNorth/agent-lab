import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from temporalio.client import WorkflowUpdateFailedError
from temporalio.exceptions import ApplicationError

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeGateway, FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities
from ticket_agent.budget import PRESETS, new_budget
from ticket_agent.models import RunInput, RunState, Step, StepStatus
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

from .conftest import REAL_IMPLEMENT_SESSION_USAGE, REAL_PLAN_SESSION_USAGE

QUEUE = "guardrail-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"
PLAN_100K = PRESETS["100k"][0]
IMPLEMENT_200K = PRESETS["200k"][1]


def worker(env, n8n, runner, gateway=None):
    acts = Activities(n8n, n8n, n8n, runner, gateway=gateway, poll_interval_s=0)
    return build_worker(env.client, acts, QUEUE)


async def start(env, preset="200k", **kwargs):
    return await env.client.start_workflow(
        TicketToMrWorkflow.run,
        RunInput("HOOK-102", preset, **kwargs),
        id=RUN_ID,
        task_queue=QUEUE,
    )


async def view_of(handle):
    return await handle.query(TicketToMrWorkflow.get_view)


async def at_state(handle, state):
    view = None
    for _ in range(300):
        view = await view_of(handle)
        if view.state == state:
            return view
        await asyncio.sleep(0.05)
    raise AssertionError(f"run never reached {state}, last state {view.state}")


async def failed_view(env, handle):
    """FAILED waits for a restart, so the run is read there. The sleep runs the retries in skipped time."""
    await env.sleep(timedelta(minutes=2))
    return await at_state(handle, RunState.FAILED)


async def act(handle, action, payload=None):
    return await handle.execute_update(TicketToMrWorkflow.act, args=[action, payload])


async def rejected(handle, action, payload=None) -> ApplicationError:
    with pytest.raises(WorkflowUpdateFailedError) as excinfo:
        await act(handle, action, payload)
    assert isinstance(excinfo.value.cause, ApplicationError)
    return excinfo.value.cause


def failing(error: IntegrationError):
    def fail(_payload):
        raise error

    return fail


def large_job(job_result):
    """A job that runs out of its allowance the first time, and finishes when it is run again."""

    def make(job):
        if job["job_id"].endswith("-implement-1"):
            used = job["limits"]["max_tokens"]
            return {
                "outcome": "interrupted",
                "branch": job["repo"]["branch"],
                "commit_count": 1,
                "files_changed": [],
                "failure": {"reason": "budget", "message": "the token allowance is spent"},
                "usage": {
                    "input_tokens": used - 100,
                    "output_tokens": 100,
                    "requests": 9,
                    "model": "mock/fixed",
                },
            }
        return job_result(job)

    return make


class HeldRunner(FakeRunner):
    """A runner whose jobs stay running until the test lets them finish."""

    def __init__(self, result) -> None:
        super().__init__(result)
        self.release = asyncio.Event()

    async def get(self, job_id):
        if not self.release.is_set():
            return {
                "state": "running",
                "progress": {"turns": 1, "tokens_so_far": 0, "last_tool": None},
            }
        return await super().get(job_id)


async def test_a_job_that_spends_its_allowance_stops_at_budget_exceeded_and_extend_continues(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(large_job(job_result))
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")

        view = await at_state(handle, RunState.BUDGET_EXCEEDED)
        assert view.gate == {
            "kind": "budget",
            "phase": "implement",
            "spent": IMPLEMENT_200K,
            "allowance": IMPLEMENT_200K,
            "default_extend_tokens": IMPLEMENT_200K,
        }
        assert [(r.step, r.status) for r in view.steps][-1] == (Step.implement, StepStatus.failed)
        assert view.steps[-1].last_error == "Stopped: budget exhausted"
        assert view.steps[-1].tokens == IMPLEMENT_200K

        assert await act(handle, "extend_budget") == {"state": "RUNNING"}
        view = await at_state(handle, RunState.AWAITING_MR_REVIEW)

    assert view.budget.phases["implement"].allowance == 2 * IMPLEMENT_200K
    assert view.budget.total_tokens == 200_000 + IMPLEMENT_200K
    assert [r.iteration for r in view.steps if r.step == Step.implement] == [1, 2]
    # Nothing finished is redone: one plan call, and the second job is a new job on the same branch.
    assert len([c for c, _ in n8n.calls if c == "llm-plan"]) == 1
    first, second = runner.started
    assert (first["job_id"], second["job_id"]) == (f"{RUN_ID}-implement-1", f"{RUN_ID}-implement-2")
    assert second["repo"] == first["repo"]
    assert second["limits"]["max_tokens"] == IMPLEMENT_200K


async def test_extend_takes_the_given_tokens_and_a_too_small_one_stops_again(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(large_job(job_result))):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")
        await at_state(handle, RunState.BUDGET_EXCEEDED)

        assert (await rejected(handle, "extend_budget", {"tokens": 0})).type == "invalid_payload"
        assert (
            await rejected(handle, "extend_budget", {"tokens": "lots"})
        ).type == "invalid_payload"
        assert (await rejected(handle, "extend_budget", {"tokens": True})).type == "invalid_payload"
        await act(handle, "extend_budget", {"tokens": 100})
        view = await at_state(handle, RunState.BUDGET_EXCEEDED)
        assert view.budget.phases["implement"].allowance == IMPLEMENT_200K + 100
        assert view.gate["spent"] == IMPLEMENT_200K
        await act(handle, "extend_budget", {"tokens": 5_000})
        view = await at_state(handle, RunState.AWAITING_MR_REVIEW)

    assert view.budget.phases["implement"].allowance == IMPLEMENT_200K + 5_100


async def test_cancel_at_budget_exceeded_ends_the_run_and_releases_the_ticket(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(large_job(job_result))):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")
        await at_state(handle, RunState.BUDGET_EXCEEDED)

        assert await act(handle, "cancel") == {"state": "CANCELLED"}
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert view.gate is None
    assert n8n.calls[-1] == ("tracker-set-status", {"ticket_id": "HOOK-102", "status": "ready"})


async def test_a_plan_below_the_minimum_stops_before_any_model_call(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env, "100k", min_llm_tokens=PLAN_100K + 1)

        view = await at_state(handle, RunState.BUDGET_EXCEEDED)
        assert view.gate["phase"] == "plan"
        assert view.gate["default_extend_tokens"] == PLAN_100K
        assert [c for c, _ in n8n.calls if c == "llm-plan"] == []

        await act(handle, "extend_budget")
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)


async def test_a_plan_the_gateway_refuses_for_budget_becomes_the_budget_gate(
    skip_env, n8n_results, job_result
):
    gateway = FakeGateway()
    refusing = FakeIntegrationClient(results=n8n_results)
    original = n8n_results["llm-plan"]
    answers = iter([IntegrationError(402, "allowance spent", False), None])

    def plan(payload):
        error = next(answers)
        if error:
            gateway.spend(payload["job_id"], PLAN_100K - 1_000, 1_000)
            raise error
        return original(payload)

    n8n_results["llm-plan"] = plan
    async with worker(skip_env, refusing, FakeRunner(job_result), gateway):
        handle = await start(skip_env, "100k")
        view = await at_state(handle, RunState.BUDGET_EXCEEDED)
        assert view.gate["phase"] == "plan"
        assert view.budget.phases["plan"].spent == PLAN_100K
        assert gateway.allowances == {f"{RUN_ID}-plan-1": PLAN_100K}

        await act(handle, "extend_budget")
        view = await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)

    assert [r.status for r in view.steps if r.step == Step.plan] == [
        StepStatus.failed,
        StepStatus.done,
    ]
    assert gateway.allowances[f"{RUN_ID}-plan-2"] == PLAN_100K


def real_sessions(job_result):
    """A runner whose plan and implement sessions report what a real run's sessions did."""

    def make(job):
        if job.get("kind") == "plan":
            return {
                "outcome": "done",
                "branch": job["repo"]["branch"],
                "commit_count": 0,
                "files_changed": [],
                "usage": REAL_PLAN_SESSION_USAGE,
                "plan": {"outcome": "plan", "plan_md": "## Plan", "confidence": "high"},
            }
        return {**job_result(job), "usage": REAL_IMPLEMENT_SESSION_USAGE}

    return make


async def test_a_claude_code_run_on_the_smallest_preset_plans_twice_without_a_budget_stop(
    skip_env, n8n_results, job_result
):
    """The ask: on 100k a Claude Code run can plan, be sent back once and plan again without stopping at the budget
    gate. One real plan session used to spend more than the plan's whole share, so the re-plan stopped at once."""
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(real_sessions(job_result))):
        handle = await start(skip_env, "100k", secret_handle="h-1", claude_model="haiku")
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "reject_plan", {"feedback": "Keep the change to the signing helper."})
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")
        view = await at_state(handle, RunState.AWAITING_MR_REVIEW)
        await handle.cancel()

    assert [r.status for r in view.steps if r.step == Step.plan] == [StepStatus.done] * 2
    # No Extend was needed, and both phases still fit their share rather than slipping past the gate.
    for phase, allowance in zip(("plan", "implement"), PRESETS["100k"], strict=True):
        assert view.budget.phases[phase].allowance == allowance
        assert view.budget.phases[phase].spent <= allowance


async def test_a_run_started_before_plan_sessions_keeps_its_old_budget(
    skip_env, n8n_results, job_result, monkeypatch
):
    """Runs in flight must replay to the same budget gates. `workflow.patched` is False on their histories, here it is
    forced False for a fresh run."""
    from temporalio import workflow

    monkeypatch.setattr(workflow, "patched", lambda patch_id: patch_id != "plan-session-budget")
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(real_sessions(job_result))):
        handle = await start(skip_env, "100k", secret_handle="h-1", claude_model="haiku")
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "reject_plan", {"feedback": "Keep the change to the signing helper."})
        view = await at_state(handle, RunState.BUDGET_EXCEEDED)
        await handle.cancel()

    old = new_budget("100k", before_plan_sessions=True)
    assert view.budget.phases["plan"].allowance == old.phases["plan"].allowance
    assert view.gate["default_extend_tokens"] == old.phases["plan"].allowance
    assert view.budget.phases["plan"].spent == sum(
        REAL_PLAN_SESSION_USAGE[k]
        for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_creation_tokens")
    )


async def test_the_gateway_ledger_replaces_the_reported_usage(skip_env, n8n_results, job_result):
    gateway = FakeGateway()
    gateway.spend(f"{RUN_ID}-plan-1", 1_234, 566)
    gateway.spend(f"{RUN_ID}-implement-1", 20_000, 3_000)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result), gateway):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")
        view = await at_state(handle, RunState.AWAITING_MR_REVIEW)

    assert view.budget.phases["plan"].spent == 1_800
    assert view.budget.phases["implement"].spent == 23_000
    assert view.budget.spent_tokens == 24_800


async def test_a_failure_that_outlasts_every_attempt_ends_failed_with_step_and_message(
    skip_env, n8n_results, job_result
):
    n8n_results["llm-plan"] = failing(IntegrationError(503, "the model host is down", True))
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await failed_view(skip_env, handle)

    assert view.state == RunState.FAILED
    assert view.error["step"] == "plan"
    assert "the model host is down" in view.error["message"]
    plan_row = next(r for r in view.steps if r.step == Step.plan)
    assert (plan_row.status, plan_row.attempts) == (StepStatus.failed, 5)
    assert len([c for c, _ in n8n.calls if c == "llm-plan"]) == 5


async def test_a_non_retryable_failure_fails_on_the_first_attempt(
    skip_env, n8n_results, job_result
):
    n8n_results["tracker-get-issue"] = failing(IntegrationError(404, "no such issue", False))
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        view = await failed_view(skip_env, handle)

    assert (view.state, view.error["step"]) == (RunState.FAILED, "fetch_ticket")
    assert view.steps[0].attempts == 1
    assert len([c for c, _ in n8n.calls if c == "tracker-get-issue"]) == 1


async def test_pause_takes_effect_at_the_next_step_boundary_and_resume_continues(
    skip_env, n8n_results, job_result
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = HeldRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")
        while not runner.started:
            await asyncio.sleep(0.05)

        assert await act(handle, "pause") == {"state": "RUNNING"}
        assert await act(handle, "pause") == {"state": "RUNNING"}
        view = await view_of(handle)
        assert (view.state, view.pause_requested) == (RunState.RUNNING, True)
        assert (await rejected(handle, "resume")).type == "invalid_state"

        runner.release.set()
        view = await at_state(handle, RunState.PAUSED)
        assert view.pause == {"reason": "user"}
        assert view.pause_requested is False
        # The step in flight finished, and the next one has not begun.
        assert view.steps[-1].step == Step.implement and view.steps[-1].status == StepStatus.done
        assert [c for c, _ in n8n.calls if c == "codehost-open-mr"] == []
        assert (await rejected(handle, "pause")).type == "invalid_state"

        assert await act(handle, "resume") == {"state": "RUNNING"}
        view = await at_state(handle, RunState.AWAITING_MR_REVIEW)

    assert view.pause is None


async def test_cancel_from_paused_ends_the_run(skip_env, n8n_results, job_result):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = HeldRunner(job_result)
    async with worker(skip_env, n8n, runner):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")
        while not runner.started:
            await asyncio.sleep(0.05)
        await act(handle, "pause")
        runner.release.set()
        await at_state(handle, RunState.PAUSED)

        await act(handle, "cancel")
        view = await handle.result()

    assert (view.state, view.pause) == (RunState.CANCELLED, None)


async def test_cancel_while_a_call_is_being_retried_ends_the_run(skip_env, n8n_results, job_result):
    n8n_results["tracker-get-issue"] = failing(IntegrationError(503, "tracker down", True))
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        while not n8n.calls:
            await asyncio.sleep(0.05)

        await act(handle, "cancel")
        view = await handle.result()

    assert view.state == RunState.CANCELLED
    assert view.steps[0].status == StepStatus.failed and view.steps[0].last_error == "Cancelled"


async def test_the_shared_limit_pauses_a_run_at_its_next_model_call_and_locks_resume(
    skip_env, n8n_results, job_result
):
    gateway = FakeGateway()
    until = datetime.now(UTC) + timedelta(hours=1)
    gateway.blocked_until = until.isoformat()
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result), gateway):
        handle = await start(skip_env)

        view = await at_state(handle, RunState.PAUSED)
        assert view.pause == {"reason": "rate_limit", "resume_after": until.isoformat()}
        assert [c for c, _ in n8n.calls if c == "llm-plan"] == []
        assert view.steps[-1].last_error == "Stopped by the shared inference limit"

        gateway.blocked_until = None
        locked = await rejected(handle, "resume")
        assert locked.type == "rate_limited"
        assert locked.details == (until.isoformat(),)

        await skip_env.sleep(3_700)
        assert await act(handle, "resume") == {"state": "RUNNING"}
        view = await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)

    assert [(r.step, r.iteration, r.status) for r in view.steps if r.step == Step.plan] == [
        (Step.plan, 1, StepStatus.failed),
        (Step.plan, 2, StepStatus.done),
    ]


async def test_a_harness_job_interrupted_by_the_limit_pauses_the_run(
    skip_env, n8n_results, job_result
):
    gateway = FakeGateway()
    until = (datetime.now(UTC) + timedelta(minutes=2)).isoformat()

    def job(j):
        if j["job_id"].endswith("-implement-1"):
            gateway.blocked_until = until
            return {
                "outcome": "interrupted",
                "branch": j["repo"]["branch"],
                "commit_count": 0,
                "files_changed": [],
                "failure": {"reason": "rate_limit", "message": "the inference limit was reached"},
                "usage": {
                    "input_tokens": 100,
                    "output_tokens": 10,
                    "requests": 1,
                    "model": "mock/fixed",
                },
            }
        return job_result(j)

    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job), gateway):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)
        await act(handle, "approve_plan")

        view = await at_state(handle, RunState.PAUSED)
        assert view.pause == {"reason": "rate_limit", "resume_after": until}
        assert view.budget.phases["implement"].spent == 110

        gateway.blocked_until = None
        await skip_env.sleep(200)
        await act(handle, "resume")
        await at_state(handle, RunState.AWAITING_MR_REVIEW)


@pytest.mark.parametrize("action", ["pause", "resume", "extend_budget"])
async def test_a_run_started_before_the_guardrails_rejects_their_actions(
    skip_env, n8n_results, job_result, monkeypatch, action
):
    """`workflow.patched` is False on a replayed pre-guardrails history. Here it is forced False for a fresh run."""
    from temporalio import workflow

    monkeypatch.setattr(workflow, "patched", lambda _id: False)
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(skip_env, n8n, FakeRunner(job_result)):
        handle = await start(skip_env)
        await at_state(handle, RunState.AWAITING_PLAN_APPROVAL)

        assert (await rejected(handle, action)).type == "invalid_state"
