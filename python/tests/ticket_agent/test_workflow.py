from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.models import RunInput, RunState, Step, StepStatus
from ticket_agent.worker import build_worker
from ticket_agent.workflows import TicketToMrWorkflow

TASK_QUEUE = "test-queue"
RUN_ID = "run-HOOK-102-aaaaaaaa"


def start(env, preset: str = "50k"):
    return env.client.execute_workflow(
        TicketToMrWorkflow.run, RunInput("HOOK-102", preset), id=RUN_ID, task_queue=TASK_QUEUE
    )


async def test_happy_path_completes_every_step(skip_env, ticket):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.COMPLETED
    assert [s.step for s in view.steps] == [Step.fetch_ticket, Step.plan, Step.implement, Step.open_mr, Step.comment]
    assert all(s.status == StepStatus.done for s in view.steps)
    assert view.ticket.key == "HOOK-102"
    assert view.result["mr_url"].startswith("http")
    assert view.error is None
    assert n8n.calls == [("jira-get-issue", {"ticket_key": "HOOK-102"})]


async def test_token_spend_is_tracked_per_phase(skip_env, ticket):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.budget.phases["plan"].spent == 1_500
    assert view.budget.phases["implement"].spent == 4_000
    assert view.budget.spent_tokens == 5_500
    assert view.budget.cost_usd > 0


async def test_query_returns_the_same_view(skip_env, ticket):
    n8n = FakeIntegrationClient(results={"jira-get-issue": ticket})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        await start(skip_env)
        queried = await skip_env.client.get_workflow_handle(RUN_ID).query(TicketToMrWorkflow.get_view)

    assert queried.state == RunState.COMPLETED
    assert queried.budget.phases["implement"].spent == 4_000


async def test_unknown_ticket_fails_fast(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(404, "Issue does not exist", False))
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.FAILED
    assert view.error == {"step": "fetch_ticket", "message": "Issue does not exist"}
    assert [s.step for s in view.steps] == [Step.fetch_ticket]
    assert view.steps[0].status == StepStatus.failed
    assert len(n8n.calls) == 1


async def test_retryable_errors_stop_after_five_attempts(skip_env):
    n8n = FakeIntegrationClient(error=IntegrationError(503, "n8n is down", True))
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert len(n8n.calls) == 5


async def test_contract_breaking_ticket_payload_fails_the_run(skip_env, ticket):
    broken = {k: v for k, v in ticket.items() if k != "summary"}
    n8n = FakeIntegrationClient(results={"jira-get-issue": broken})
    async with build_worker(skip_env.client, n8n, TASK_QUEUE, stub_delay_s=0):
        view = await start(skip_env)

    assert view.state == RunState.FAILED
    assert view.error["step"] == "fetch_ticket"
    assert "summary" in view.error["message"]
