import asyncio
from datetime import timedelta

from temporalio import activity, workflow
from temporalio.client import Client
from temporalio.worker import Worker


@activity.defn
async def greet(name: str) -> str:
    return f"Hello, {name}!"


@workflow.defn
class GreetingWorkflow:
    @workflow.run
    async def run(self, name: str) -> str:
        result = await workflow.execute_activity(
            greet,
            name,
            start_to_close_timeout=timedelta(seconds=30),
        )
        return result


async def main():
    client = await Client.connect("localhost:7233")

    async with Worker(
        client,
        task_queue="getting-started",
        workflows=[GreetingWorkflow],
        activities=[greet],
    ):
        print("Worker running on task queue: getting-started")
        await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
