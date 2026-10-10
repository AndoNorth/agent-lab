import asyncio
import logging

from temporalio.client import Client
from temporalio.worker import Worker

from n8n_integration.client import IntegrationCaller, IntegrationClient
from ticket_agent.activities import Activities
from ticket_agent.config import Settings
from ticket_agent.workflows import TicketToMrWorkflow


def build_worker(client: Client, n8n: IntegrationCaller, task_queue: str, stub_delay_s: float) -> Worker:
    acts = Activities(n8n, stub_delay_s)
    return Worker(
        client,
        task_queue=task_queue,
        workflows=[TicketToMrWorkflow],
        activities=[acts.fetch_ticket, acts.llm_plan, acts.llm_implement, acts.open_mr, acts.comment_ticket],
    )


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = Settings.from_env()
    client = await Client.connect(settings.temporal_address)
    n8n = IntegrationClient(settings.n8n_base_url, settings.integration_key)
    logging.info("worker starting on task queue %s", settings.task_queue)
    await build_worker(client, n8n, settings.task_queue, settings.stub_delay_s).run()


if __name__ == "__main__":
    asyncio.run(main())
