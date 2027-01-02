from types import SimpleNamespace

import pytest
from temporalio.service import RPCError, RPCStatusCode

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeGateway, FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities
from ticket_agent.models import RunInput, RunState
from ticket_agent.service import (
    HarnessRefused,
    InvalidRequest,
    InvalidState,
    RateLimited,
    ResumeLocked,
    RunnerUnavailable,
    RunService,
    TicketBusy,
    WorkerUnavailable,
)
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

QUEUE = "service-test"


def worker(env, n8n, runner=None, gateway=None):
    acts = Activities(n8n, n8n, n8n, runner or FakeRunner(), gateway=gateway, poll_interval_s=0)
    return build_worker(env.client, acts, QUEUE)


async def test_start_runs_to_completion_and_is_listed(
    local_env, ticket, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)
        await service.act(run_id, "approve_plan", None)
        await waiting_run_state(service, run_id, RunState.AWAITING_MR_REVIEW, eventually)
        await service.act(run_id, "approve_mr", None)
        await local_env.client.get_workflow_handle(run_id).result()

        view = await service.get(run_id)

        async def listed():
            return await service.list()

        rows = await eventually(listed)

    assert run_id.startswith("run-HOOK-102-")
    assert len(run_id.rsplit("-", 1)[1]) == 8
    assert view.state == RunState.COMPLETED
    assert rows[0].run_id == run_id
    assert rows[0].ticket_id == "HOOK-102"
    assert rows[0].title == ticket["title"]
    assert rows[0].ticket_id == "HOOK-102"
    assert rows[0].state == RunState.COMPLETED
    assert rows[0].spent_tokens == 5_500
    assert rows[0].total_tokens == 200_000


async def test_unknown_run_is_none(local_env):
    assert (
        await RunService(local_env.client, QUEUE, check_worker=False).get("run-NOPE-aaaaaaaa")
        is None
    )


@pytest.mark.parametrize(
    ("ticket_id", "preset"),
    [
        ("HOOK-102; x", "200k"),
        ("a/b", "200k"),
        ("a" * 65, "200k"),
        ("", "200k"),
        ("HOOK-102", "100K"),
        ("HOOK-102", ""),
    ],
)
async def test_start_rejects_invalid_requests(local_env, ticket_id, preset):
    service = RunService(local_env.client, QUEUE, check_worker=False)

    with pytest.raises(InvalidRequest):
        await service.start(ticket_id, preset)


async def test_get_without_a_worker_is_a_degraded_view(local_env):
    run_id = "run-HOOK-102-bbbbbbbb"
    await local_env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", "200k"), id=run_id, task_queue=QUEUE
    )
    service = RunService(local_env.client, QUEUE, check_worker=False, query_timeout_s=0.5)

    view = await service.get(run_id)

    assert (view.state, view.degraded, view.gate, view.rate) == (RunState.UNKNOWN, True, None, None)
    assert view.ticket["key"] == "HOOK-102"


async def test_list_survives_one_run_whose_query_fails(local_env, eventually, monkeypatch):
    service = RunService(local_env.client, QUEUE, check_worker=False)
    first = await service.start("HOOK-102", "100k")
    second = await service.start("HOOK-103", "100k")
    healthy_get = service.get

    async def flaky_get(run_id):
        if run_id == second:
            raise RuntimeError("query failed")
        return await healthy_get(run_id)

    monkeypatch.setattr(service, "get", flaky_get)
    monkeypatch.setattr(service, "_query_timeout_s", 0.5)

    async def both_listed():
        rows = await service.list()
        return rows if len(rows) == 2 else None

    rows = {r.run_id: r for r in await eventually(both_listed)}

    assert rows[second].state == RunState.UNKNOWN
    assert rows[first].run_id == first


async def test_non_run_id_is_none_without_querying(local_env):
    class Boom:
        def get_workflow_handle(self, _):
            raise AssertionError("must not query")

    assert await RunService(Boom(), QUEUE).get("rate-limiter") is None


@pytest.mark.parametrize("failing", ["list_workflows", "start_workflow"])
async def test_start_maps_an_unavailable_server_to_worker_unavailable(failing):
    class Down:
        async def list_workflows(self, *args, **kwargs):
            if failing == "list_workflows":
                raise RPCError("down", RPCStatusCode.UNAVAILABLE, b"")
            return
            yield

        async def count_workflows(self, *args, **kwargs):
            return SimpleNamespace(count=0)

        async def start_workflow(self, *args, **kwargs):
            raise RPCError("down", RPCStatusCode.UNAVAILABLE, b"")

    with pytest.raises(WorkerUnavailable):
        await RunService(Down(), QUEUE, check_worker=False).start("HOOK-102", "200k")


async def waiting_run(service, eventually, state: RunState = RunState.AWAITING_PLAN_APPROVAL):
    run_id = await service.start("HOOK-102", "200k")

    async def reached():
        view = await service.get(run_id)
        return view if view.state == state else None

    await eventually(reached)
    return run_id


async def test_act_drives_a_run_through_both_gates(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)

        assert await service.act(run_id, "approve_plan", None) == {"state": "RUNNING"}
        await waiting_run_state(service, run_id, RunState.AWAITING_MR_REVIEW, eventually)
        assert await service.act(run_id, "approve_mr", None) == {"state": "RUNNING"}
        await local_env.client.get_workflow_handle(run_id).result()
        view = await service.get(run_id)

    assert view.state == RunState.COMPLETED


async def waiting_run_state(service, run_id, state, eventually):
    async def reached():
        view = await service.get(run_id)
        return view if view.state == state else None

    return await eventually(reached)


async def test_act_in_the_wrong_state_raises_invalid_state_with_the_state(
    local_env, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)

        with pytest.raises(InvalidState) as excinfo:
            await service.act(run_id, "approve_mr", None)

        assert excinfo.value.state == "AWAITING_PLAN_APPROVAL"
        assert (await service.get(run_id)).state == RunState.AWAITING_PLAN_APPROVAL


async def test_a_failed_run_stays_open_so_it_is_active_and_busy_until_it_is_restarted(
    local_env, n8n_results, job_result, eventually
):
    answer = n8n_results["tracker-get-issue"]
    failures = ["Issue does not exist"]

    def get_issue(payload):
        if failures:
            raise IntegrationError(404, failures.pop(), False)
        return answer

    n8n_results["tracker-get-issue"] = get_issue
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(local_env, n8n, FakeRunner(job_result)):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually, RunState.FAILED)

        async def counted():
            return await service.active() == 1

        await eventually(counted)

        async def busy():
            try:
                await service.start("HOOK-102", "200k")
            except TicketBusy as err:
                return err.run_id
            return None

        assert await eventually(busy) == run_id
        with pytest.raises(InvalidState) as excinfo:
            await service.act(run_id, "approve_plan", None)
        assert excinfo.value.state == "FAILED"

        assert await service.act(run_id, "restart", None) == {"state": "RUNNING"}
        await waiting_run_state(service, run_id, RunState.AWAITING_PLAN_APPROVAL, eventually)
        with pytest.raises(InvalidState) as excinfo:
            await service.act(run_id, "restart", None)
        assert excinfo.value.state == "AWAITING_PLAN_APPROVAL"


async def test_a_failed_run_that_is_cancelled_frees_the_ticket_and_answers_invalid_state(
    local_env,
    eventually,
):
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    async with worker(local_env, n8n, FakeRunner()):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually, RunState.FAILED)

        assert await service.act(run_id, "cancel", None) == {"state": "CANCELLED"}
        await local_env.client.get_workflow_handle(run_id).result()
        assert (await service.get(run_id)).state == RunState.CANCELLED

        # A finished run no longer takes updates, which is a state problem and not a missing run.
        for action in ("restart", "cancel"):
            with pytest.raises(InvalidState) as excinfo:
                await service.act(run_id, action, None)
            assert excinfo.value.state == "CANCELLED"
        assert await service.active() == 0


async def test_act_with_bad_feedback_is_an_invalid_request(
    local_env, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)

        with pytest.raises(InvalidRequest, match="invalid_payload"):
            await service.act(run_id, "reject_plan", {"feedback": " "})


async def test_act_on_an_unknown_or_malformed_run_is_none(local_env):
    service = RunService(local_env.client, QUEUE, check_worker=False)

    assert await service.act("run-NOPE-aaaaaaaa", "approve_plan", None) is None
    assert await service.act("rate-limiter", "approve_plan", None) is None


async def test_act_rejects_unregistered_actions(local_env):
    with pytest.raises(InvalidRequest, match="unknown_action"):
        await RunService(local_env.client, QUEUE, check_worker=False).act(
            "run-HOOK-102-aaaaaaaa", "explode", None
        )


async def test_act_without_a_worker_raises_worker_unavailable(local_env):
    run_id = "run-HOOK-102-cccccccc"
    await local_env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", "200k"), id=run_id, task_queue=QUEUE
    )
    service = RunService(local_env.client, QUEUE, check_worker=False, query_timeout_s=0.5)

    with pytest.raises(WorkerUnavailable):
        await service.act(run_id, "approve_plan", None)


async def test_act_with_no_poller_on_the_task_queue_is_worker_unavailable_without_sending_the_update():
    class NoPollers:
        namespace = "default"
        workflow_service = SimpleNamespace(
            describe_task_queue=lambda request, timeout=None: _no_pollers()
        )

        def get_workflow_handle(self, _):
            raise AssertionError("an update must not be sent to a queue nobody polls")

    async def _no_pollers():
        return SimpleNamespace(pollers=[])

    with pytest.raises(WorkerUnavailable):
        await RunService(NoPollers(), QUEUE).act("run-HOOK-102-aaaaaaaa", "cancel", None)


async def test_a_gate_survives_a_worker_restart(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    service = RunService(local_env.client, QUEUE, check_worker=False)
    async with worker(local_env, n8n, runner):
        run_id = await waiting_run(service, eventually)
        before = (await service.get(run_id)).gate

    async with worker(local_env, n8n, runner):
        after = (await service.get(run_id)).gate
        await service.act(run_id, "approve_plan", None)
        await waiting_run_state(service, run_id, RunState.AWAITING_MR_REVIEW, eventually)

    assert after == before
    assert after["kind"] == "plan"
    assert [name for name, _ in n8n.calls].count("llm-plan") == 1


async def test_a_second_run_on_a_running_ticket_is_busy_and_a_finished_one_is_not(
    local_env, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)

        async def visible():
            try:
                await service.start("HOOK-102", "200k")
            except TicketBusy as busy:
                return busy
            return None

        busy = await eventually(visible)
        # A ticket whose id merely starts the same way is a different ticket.
        other = await service.start("HOOK-10", "200k")
        await service.act(run_id, "approve_plan", None)
        await waiting_run_state(service, run_id, RunState.AWAITING_MR_REVIEW, eventually)
        await service.act(run_id, "approve_mr", None)
        await local_env.client.get_workflow_handle(run_id).result()

        async def free():
            try:
                return await service.start("HOOK-102", "200k")
            except TicketBusy:
                return None

        again = await eventually(free)

    assert busy.run_id == run_id
    assert other.startswith("run-HOOK-10-")
    assert again != run_id


async def test_the_run_list_carries_the_current_steps_started_at_for_an_open_run(
    local_env, n8n_results, job_result, eventually
):
    # Intent: issue #212, a board card counts its wait from the current step row's started_at.
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(local_env, n8n, FakeRunner(job_result)):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)

        view = await service.get(run_id)
        rows = await service.list()

    row = next(r for r in rows if r.run_id == run_id)
    current = [s for s in view.steps if s.step == view.current_step][-1]
    assert view.state == RunState.AWAITING_PLAN_APPROVAL
    assert current.started_at is not None
    assert row.step_started_at == current.started_at
    assert row.step_started_at != row.updated_at


async def test_the_run_list_is_capped_but_keeps_running_runs(local_env, eventually, monkeypatch):
    monkeypatch.setattr("ticket_agent.service.LIST_RECENT", 2)
    service = RunService(local_env.client, QUEUE, check_worker=False, query_timeout_s=0.2)
    ids = [await service.start(f"T-{n}", "100k") for n in range(4)]

    async def listed():
        rows = await service.list()
        return rows if len(rows) == 4 else None

    # Nothing has finished, so the two older runs only show because they are still running.
    rows = await eventually(listed)

    assert {r.run_id for r in rows} == set(ids)


async def test_start_is_refused_while_the_runner_guard_refuses(local_env):
    runner = FakeRunner()
    runner.refusal = "CLAUDE_CODE_OAUTH_TOKEN is set"
    service = RunService(local_env.client, QUEUE, check_worker=False, runner=runner)

    with pytest.raises(HarnessRefused, match="OAUTH"):
        await service.start("HOOK-102", "200k")


async def test_artifacts_of_a_run_come_from_the_runner(
    local_env, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False, runner=runner)
        run_id = await waiting_run(service, eventually)
        runner.stored[run_id] = {"spec.md": {"name": "spec.md", "version": 1, "content": "# Spec"}}

        assert [a["name"] for a in await service.artifacts(run_id)] == ["spec.md"]
        assert (await service.artifact(run_id, "spec.md", None))["content"] == "# Spec"
        assert await service.artifact(run_id, "nope.md", None) is None
        assert await service.artifacts("run-NOPE-aaaaaaaa") is None
        assert await service.artifacts("../etc") is None

        runner.error = IntegrationError(503, "down", True)
        with pytest.raises(RunnerUnavailable):
            await service.artifacts(run_id)


async def test_trace_of_a_step_comes_from_the_runner_by_job_id(
    local_env, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    entries = [{"seq": 1, "kind": "tool_call", "tool": "Read", "summary": "Read a.py"}]
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, QUEUE, check_worker=False, runner=runner)
        run_id = await waiting_run(service, eventually)
        await service.act(run_id, "approve_plan", None)
        await waiting_run_state(service, run_id, RunState.AWAITING_MR_REVIEW, eventually)
        runner.traces[f"{run_id}-implement-1"] = entries

        assert await service.trace(run_id, "implement", 1) == entries
        assert await service.trace(run_id, "plan", 1) == []
        assert await service.trace(run_id, "implement", 2) is None
        assert await service.trace("run-NOPE-aaaaaaaa", "implement", 1) is None

        runner.error = IntegrationError(503, "down", True)
        with pytest.raises(RunnerUnavailable):
            await service.trace(run_id, "implement", 1)
        await service.act(run_id, "cancel", None)


async def test_cancel_through_the_service_ends_a_waiting_run(
    local_env, n8n_results, job_result, eventually
):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(local_env, n8n, FakeRunner(job_result)):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually)

        assert await service.act(run_id, "cancel", None) == {"state": "CANCELLED"}
        await local_env.client.get_workflow_handle(run_id).result()

        assert (await service.get(run_id)).state == RunState.CANCELLED
        with pytest.raises(InvalidState):
            await service.act(run_id, "cancel", None)


async def test_answer_is_checked_against_the_questions_the_run_is_waiting_on(
    local_env, n8n_results, job_result, eventually
):
    usage = {"input_tokens": 10, "output_tokens": 5, "model": "mock/fixed"}
    n8n_results["llm-plan"] = lambda payload: (
        {"outcome": "plan", "plan_md": "p", "confidence": 0.9, "usage": usage}
        if payload["answers"]
        else {
            "outcome": "questions",
            "questions": ["Which payment?", "Which currency?"],
            "usage": usage,
        }
    )
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(local_env, n8n, FakeRunner(job_result)):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await waiting_run(service, eventually, RunState.AWAITING_ANSWER)

        with pytest.raises(InvalidState) as wrong_state:
            await service.act(run_id, "approve_plan", None)
        assert wrong_state.value.state == "AWAITING_ANSWER"
        for bad in (
            None,
            {"answers": [{"id": "q1", "text": "card"}]},
            {"answers": [{"id": "q1", "text": "a"}, {"id": "q9", "text": "b"}]},
            {"answers": [{"id": "q1", "text": "a"}, {"id": "q2", "text": ""}]},
        ):
            with pytest.raises(InvalidRequest, match="invalid_payload"):
                await service.act(run_id, "answer", bad)
        view = await service.get(run_id)
        assert view.state == RunState.AWAITING_ANSWER
        assert [q["id"] for q in view.gate["questions"]] == ["q1", "q2"]

        good = {"answers": [{"id": "q2", "text": "usd"}, {"id": "q1", "text": "card"}]}
        assert await service.act(run_id, "answer", good) == {"state": "RUNNING"}
        await waiting_run_state(service, run_id, RunState.AWAITING_PLAN_APPROVAL, eventually)
        with pytest.raises(InvalidState) as again:
            await service.act(run_id, "answer", good)

    assert again.value.state == "AWAITING_PLAN_APPROVAL"


async def started_without_worker(env, ticket_id: str):
    """A run that exists in Temporal while no worker is running, which is what an offline worker leaves behind."""
    run_id = f"run-{ticket_id}-bbbbbbbb"
    await env.client.start_workflow(
        TicketToMrWorkflow.run,
        RunInput(ticket_id, "200k"),
        id=run_id,
        task_queue=QUEUE,
        memo={"preset": "400k"},
    )
    return run_id


async def test_a_start_with_no_worker_polling_is_refused_and_creates_no_run(local_env):
    service = RunService(local_env.client, QUEUE)

    with pytest.raises(WorkerUnavailable):
        await service.start("HOOK-102", "200k")

    assert await service.active() == 0


async def test_a_start_with_a_worker_polling_goes_through(local_env, n8n_results, eventually):
    async with worker(local_env, FakeIntegrationClient(results=n8n_results)):
        service = RunService(local_env.client, QUEUE)

        async def polled():
            return await service._worker_online()

        await eventually(polled)
        assert (await service.start("HOOK-102", "200k")).startswith("run-HOOK-102-")


async def test_a_degraded_view_keeps_the_preset_from_the_memo(local_env):
    run_id = await started_without_worker(local_env, "HOOK-102")

    view = await RunService(local_env.client, QUEUE, query_timeout_s=0.5).get(run_id)

    assert view.degraded and view.state == RunState.UNKNOWN
    assert view.budget.preset == "400k"


async def test_the_run_list_shows_a_run_it_cannot_read_as_unknown_with_no_spend(
    local_env, eventually
):
    run_id = await started_without_worker(local_env, "HOOK-102")
    service = RunService(local_env.client, QUEUE, query_timeout_s=0.5, check_worker=False)

    async def listed():
        return await service.list()

    row = (await eventually(listed))[0]

    assert (row.run_id, row.state, row.spent_tokens, row.total_tokens, row.cost_usd) == (
        run_id,
        RunState.UNKNOWN,
        None,
        None,
        None,
    )


async def test_rate_counts_the_runs_started_in_the_last_hour_without_a_worker(
    local_env, eventually
):
    await started_without_worker(local_env, "HOOK-101")
    await started_without_worker(local_env, "HOOK-102")
    service = RunService(local_env.client, QUEUE, rate_cap=5, gateway=FakeGateway())

    async def counted():
        return (await service.rate(fresh=True)) if await service.active() == 2 else None

    rate = await eventually(counted)

    assert (rate["used"], rate["cap"], rate["window_s"], rate["degraded"]) == (2, 5, 3600, True)
    assert 3500 < rate["resets_in_s"] <= 3600
    assert rate["llm_blocked_until"] is None and rate["tpm_limit"] == 600_000
    assert await service.active() == 2


async def test_the_sixth_start_in_an_hour_is_refused_with_the_cap_and_when_it_frees(
    local_env, eventually
):
    service = RunService(local_env.client, QUEUE, rate_cap=2, check_worker=False)
    await service.start("HOOK-101", "100k")
    await service.start("HOOK-102", "100k")

    async def counted():
        return await service.active() == 2

    await eventually(counted)
    with pytest.raises(RateLimited) as excinfo:
        await service.start("HOOK-103", "100k")

    assert excinfo.value.error == "rate_cap"
    assert (excinfo.value.body["used"], excinfo.value.body["cap"]) == (2, 2)
    assert 3500 < excinfo.value.body["retry_after_s"] <= 3600


async def test_a_start_while_the_shared_limit_holds_is_refused_as_llm_limit(local_env):
    gateway = FakeGateway()
    gateway.blocked_until = "2030-01-01T00:00:00+00:00"
    service = RunService(local_env.client, QUEUE, gateway=gateway, check_worker=False)

    with pytest.raises(RateLimited) as excinfo:
        await service.start("HOOK-102", "100k")

    assert excinfo.value.error == "llm_limit"
    assert excinfo.value.body["blocked_until"] == "2030-01-01T00:00:00+00:00"
    assert excinfo.value.body["retry_after_s"] > 0


async def test_a_failing_call_shows_as_a_retry_on_the_run_and_its_row(
    local_env, n8n_results, eventually
):
    n8n_results["tracker-get-issue"] = _failing(IntegrationError(503, "tracker down", True))
    async with worker(local_env, FakeIntegrationClient(results=n8n_results)):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await service.start("HOOK-102", "100k")

        async def retrying():
            view = await service.get(run_id)
            return view if view.retry else None

        view = await eventually(retrying)

    assert view.retry["step"] == "fetch_ticket"
    assert view.retry["attempt"] >= 2 and view.retry["max_attempts"] == 5
    assert "tracker down" in view.retry["last_error"]
    assert view.retry["next_retry_at"]
    assert (view.steps[0].status.value, view.steps[0].attempts) == (
        "retrying",
        view.retry["attempt"],
    )


async def test_a_locked_resume_raises_resume_locked_with_the_time(
    local_env, n8n_results, eventually
):
    gateway = FakeGateway()
    gateway.blocked_until = "2999-01-01T00:00:00+00:00"
    async with worker(local_env, FakeIntegrationClient(results=n8n_results), gateway=gateway):
        service = RunService(local_env.client, QUEUE, check_worker=False)
        run_id = await service.start("HOOK-102", "100k")
        await waiting_run_state(service, run_id, RunState.PAUSED, eventually)

        with pytest.raises(ResumeLocked) as excinfo:
            await service.act(run_id, "resume", None)

    assert excinfo.value.resume_after == "2999-01-01T00:00:00+00:00"


def _failing(error):
    def fail(_payload):
        raise error

    return fail


async def test_a_start_with_an_own_token_ignores_the_shared_limit(local_env):
    from ticket_agent.secrets import SecretStore

    gateway = FakeGateway()
    gateway.blocked_until = "2030-01-01T00:00:00+00:00"
    secrets = SecretStore()
    handle = secrets.put("own-token-value")
    service = RunService(
        local_env.client, QUEUE, gateway=gateway, check_worker=False, secrets=secrets
    )

    run_id = await service.start("HOOK-102", "100k", secret_handle=handle)

    assert run_id.startswith("run-HOOK-102-")
