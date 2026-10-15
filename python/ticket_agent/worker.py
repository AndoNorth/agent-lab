import asyncio
import logging

from temporalio.client import Client
from temporalio.worker import Worker

from n8n_integration.client import IntegrationClient
from n8n_integration.runner import RunnerClient
from providers.model import require_model_keys
from ticket_agent.activities import Activities
from ticket_agent.config import Settings
from ticket_agent.workflows import TicketToMrWorkflow


def build_worker(client: Client, acts: Activities, task_queue: str) -> Worker:
    return Worker(client, task_queue=task_queue, workflows=[TicketToMrWorkflow], activities=acts.all)


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    require_model_keys({"MODEL_PLAN": settings.model_plan, "MODEL_IMPLEMENT": settings.model_implement})
    client = await Client.connect(settings.temporal_address)
    key = settings.integration_key
    acts = Activities(
        IntegrationClient(settings.tracker_base_url, key),
        IntegrationClient(settings.codehost_base_url, key),
        IntegrationClient(settings.llm_base_url, key),
        RunnerClient(settings.runner_url),
        # n8n's own node times out ten seconds earlier, so its contract answer arrives before this gives up.
        llm_timeout_s=settings.llm_plan_timeout_s - 5,
        harness_timeout_s=settings.harness_timeout_s,
    )
    logging.info("worker starting on task queue %s", settings.task_queue)
    await build_worker(client, acts, settings.task_queue).run()


if __name__ == "__main__":
    asyncio.run(main())
