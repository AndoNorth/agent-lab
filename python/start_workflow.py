import asyncio
import uuid

from temporalio.client import Client

from worker import GreetingWorkflow


async def main():
    client = await Client.connect("localhost:7233")

    workflow_id = f"greeting-{uuid.uuid4().hex[:8]}"

    result = await client.execute_workflow(
        GreetingWorkflow.run,
        "Temporal",
        id=workflow_id,
        task_queue="getting-started",
    )

    print(f"Workflow ID: {workflow_id}")
    print(f"Result: {result}")


if __name__ == "__main__":
    asyncio.run(main())
