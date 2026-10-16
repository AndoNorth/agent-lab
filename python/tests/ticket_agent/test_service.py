import pytest
from temporalio.service import RPCError, RPCStatusCode

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities
from ticket_agent.models import RunInput, RunState
from ticket_agent.service import HarnessRefused, InvalidRequest, InvalidState, RunnerUnavailable, RunService, TicketBusy, WorkerUnavailable
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

TASK_QUEUE = "service-test"


def worker(env, n8n, runner=None):
    acts = Activities(n8n, n8n, n8n, runner or FakeRunner(), poll_interval_s=0)
    return build_worker(env.client, acts, TASK_QUEUE)


async def test_start_runs_to_completion_and_is_listed(local_env, ticket, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, TASK_QUEUE)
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
    assert await RunService(local_env.client, TASK_QUEUE).get("run-NOPE-aaaaaaaa") is None


@pytest.mark.parametrize(
    ("ticket_id", "preset"),
    [("HOOK-102; x", "200k"), ("a/b", "200k"), ("a" * 65, "200k"), ("", "200k"), ("HOOK-102", "100K"), ("HOOK-102", "")],
)
async def test_start_rejects_invalid_requests(local_env, ticket_id, preset):
    service = RunService(local_env.client, TASK_QUEUE)

    with pytest.raises(InvalidRequest):
        await service.start(ticket_id, preset)


async def test_get_without_a_worker_raises_worker_unavailable(local_env):
    run_id = "run-HOOK-102-bbbbbbbb"
    await local_env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", "200k"), id=run_id, task_queue=TASK_QUEUE
    )
    service = RunService(local_env.client, TASK_QUEUE, query_timeout_s=0.5)

    with pytest.raises(WorkerUnavailable):
        await service.get(run_id)


async def test_list_survives_one_run_whose_query_fails(local_env, eventually, monkeypatch):
    service = RunService(local_env.client, TASK_QUEUE)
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

    assert await RunService(Boom(), TASK_QUEUE).get("rate-limiter") is None


@pytest.mark.parametrize("failing", ["list_workflows", "start_workflow"])
async def test_start_maps_an_unavailable_server_to_worker_unavailable(failing):
    class Down:
        async def list_workflows(self, *args, **kwargs):
            if failing == "list_workflows":
                raise RPCError("down", RPCStatusCode.UNAVAILABLE, b"")
            return
            yield

        async def start_workflow(self, *args, **kwargs):
            raise RPCError("down", RPCStatusCode.UNAVAILABLE, b"")

    with pytest.raises(WorkerUnavailable):
        await RunService(Down(), TASK_QUEUE).start("HOOK-102", "200k")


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
        service = RunService(local_env.client, TASK_QUEUE)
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


async def test_act_in_the_wrong_state_raises_invalid_state_with_the_state(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await waiting_run(service, eventually)

        with pytest.raises(InvalidState) as excinfo:
            await service.act(run_id, "approve_mr", None)

        assert excinfo.value.state == "AWAITING_PLAN_APPROVAL"
        assert (await service.get(run_id)).state == RunState.AWAITING_PLAN_APPROVAL


async def test_act_on_a_finished_run_is_invalid_state_not_not_found(local_env):
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    runner = FakeRunner()
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await service.start("HOOK-102", "200k")
        await local_env.client.get_workflow_handle(run_id).result()
        assert (await service.get(run_id)).state == RunState.FAILED

        with pytest.raises(InvalidState) as excinfo:
            await service.act(run_id, "approve_plan", None)

    assert excinfo.value.state == "FAILED"


async def test_act_with_bad_feedback_is_an_invalid_request(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await waiting_run(service, eventually)

        with pytest.raises(InvalidRequest, match="invalid_payload"):
            await service.act(run_id, "reject_plan", {"feedback": " "})


async def test_act_on_an_unknown_or_malformed_run_is_none(local_env):
    service = RunService(local_env.client, TASK_QUEUE)

    assert await service.act("run-NOPE-aaaaaaaa", "approve_plan", None) is None
    assert await service.act("rate-limiter", "approve_plan", None) is None


async def test_act_rejects_unregistered_actions(local_env):
    with pytest.raises(InvalidRequest, match="unknown_action"):
        await RunService(local_env.client, TASK_QUEUE).act("run-HOOK-102-aaaaaaaa", "pause", None)


async def test_act_without_a_worker_raises_worker_unavailable(local_env):
    run_id = "run-HOOK-102-cccccccc"
    await local_env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", "200k"), id=run_id, task_queue=TASK_QUEUE
    )
    service = RunService(local_env.client, TASK_QUEUE, query_timeout_s=0.5)

    with pytest.raises(WorkerUnavailable):
        await service.act(run_id, "approve_plan", None)


async def test_a_gate_survives_a_worker_restart(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    service = RunService(local_env.client, TASK_QUEUE)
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


async def test_a_second_run_on_a_running_ticket_is_busy_and_a_finished_one_is_not(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, TASK_QUEUE)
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


async def test_the_run_list_is_capped_but_keeps_running_runs(local_env, eventually, monkeypatch):
    monkeypatch.setattr("ticket_agent.service.LIST_RECENT", 2)
    service = RunService(local_env.client, TASK_QUEUE, query_timeout_s=0.2)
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
    service = RunService(local_env.client, TASK_QUEUE, runner=runner)

    with pytest.raises(HarnessRefused, match="OAUTH"):
        await service.start("HOOK-102", "200k")


async def test_trace_of_a_step_comes_from_the_runner_by_job_id(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    runner = FakeRunner(job_result)
    entries = [{"seq": 1, "kind": "tool_call", "tool": "Read", "summary": "Read a.py"}]
    async with worker(local_env, n8n, runner):
        service = RunService(local_env.client, TASK_QUEUE, runner=runner)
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


async def test_cancel_through_the_service_ends_a_waiting_run(local_env, n8n_results, job_result, eventually):
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(local_env, n8n, FakeRunner(job_result)):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await waiting_run(service, eventually)

        assert await service.act(run_id, "cancel", None) == {"state": "CANCELLED"}
        await local_env.client.get_workflow_handle(run_id).result()

        assert (await service.get(run_id)).state == RunState.CANCELLED
        with pytest.raises(InvalidState):
            await service.act(run_id, "cancel", None)


async def test_answer_is_checked_against_the_questions_the_run_is_waiting_on(local_env, n8n_results, job_result, eventually):
    usage = {"input_tokens": 10, "output_tokens": 5, "model": "mock/fixed"}
    n8n_results["llm-plan"] = lambda payload: (
        {"outcome": "plan", "plan_md": "p", "confidence": 0.9, "usage": usage}
        if payload["answers"]
        else {"outcome": "questions", "questions": ["Which payment?", "Which currency?"], "usage": usage}
    )
    n8n = FakeIntegrationClient(results=n8n_results)
    async with worker(local_env, n8n, FakeRunner(job_result)):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await waiting_run(service, eventually, RunState.AWAITING_ANSWER)

        with pytest.raises(InvalidState) as wrong_state:
            await service.act(run_id, "approve_plan", None)
        assert wrong_state.value.state == "AWAITING_ANSWER"
        for bad in (None, {"answers": [{"id": "q1", "text": "card"}]}, {"answers": [{"id": "q1", "text": "a"}, {"id": "q9", "text": "b"}]},
                    {"answers": [{"id": "q1", "text": "a"}, {"id": "q2", "text": ""}]}):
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
