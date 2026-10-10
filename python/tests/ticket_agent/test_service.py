import pytest
from temporalio.service import RPCError, RPCStatusCode

from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.models import RunInput, RunState
from ticket_agent.service import InvalidRequest, RunService, WorkerUnavailable
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

TASK_QUEUE = "service-test"


async def test_start_runs_to_completion_and_is_listed(local_env, ticket, eventually):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(local_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        service = RunService(local_env.client, TASK_QUEUE)
        run_id = await service.start("HOOK-102", "50k")
        await local_env.client.get_workflow_handle(run_id).result()

        view = await service.get(run_id)

        async def listed():
            return await service.list()

        rows = await eventually(listed)

    assert run_id.startswith("run-HOOK-102-")
    assert len(run_id.rsplit("-", 1)[1]) == 8
    assert view.state == RunState.COMPLETED
    assert rows[0].run_id == run_id
    assert rows[0].ticket_key == "HOOK-102"
    assert rows[0].summary == ticket["summary"]
    assert rows[0].state == RunState.COMPLETED
    assert rows[0].spent_tokens == 5_500
    assert rows[0].total_tokens == 50_000


async def test_two_runs_on_one_ticket_get_distinct_ids(local_env, ticket, eventually):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(local_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        service = RunService(local_env.client, TASK_QUEUE)
        first = await service.start("HOOK-102", "25k")
        second = await service.start("HOOK-102", "25k")
        for run_id in (first, second):
            await local_env.client.get_workflow_handle(run_id).result()

        async def both_listed():
            rows = await service.list()
            return rows if len(rows) == 2 else None

        rows = await eventually(both_listed)

    assert first != second
    assert {r.run_id for r in rows} == {first, second}


async def test_unknown_run_is_none(local_env):
    assert await RunService(local_env.client, TASK_QUEUE).get("run-NOPE-1-aaaaaaaa") is None


@pytest.mark.parametrize(
    ("ticket_key", "preset"),
    [("hook-102", "50k"), ("HOOK-102; x", "50k"), ("HOOK102", "50k"), ("", "50k"), ("HOOK-102", "25K"), ("HOOK-102", "")],
)
async def test_start_rejects_invalid_requests(local_env, ticket_key, preset):
    service = RunService(local_env.client, TASK_QUEUE)

    with pytest.raises(InvalidRequest):
        await service.start(ticket_key, preset)


async def test_get_without_a_worker_raises_worker_unavailable(local_env):
    run_id = "run-HOOK-102-bbbbbbbb"
    await local_env.client.start_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", "50k"), id=run_id, task_queue=TASK_QUEUE
    )
    service = RunService(local_env.client, TASK_QUEUE, query_timeout_s=0.5)

    with pytest.raises(WorkerUnavailable):
        await service.get(run_id)


async def test_list_survives_one_run_whose_query_fails(local_env, eventually, monkeypatch):
    service = RunService(local_env.client, TASK_QUEUE)
    first = await service.start("HOOK-102", "25k")
    second = await service.start("HOOK-103", "25k")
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


async def test_start_maps_an_unavailable_server_to_worker_unavailable():
    class Down:
        async def start_workflow(self, *args, **kwargs):
            raise RPCError("down", RPCStatusCode.UNAVAILABLE, b"")

    with pytest.raises(WorkerUnavailable):
        await RunService(Down(), TASK_QUEUE).start("HOOK-102", "50k")
