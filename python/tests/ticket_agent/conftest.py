import asyncio

import pytest
from temporalio.testing import WorkflowEnvironment


@pytest.fixture
async def skip_env():
    async with await WorkflowEnvironment.start_time_skipping() as env:
        yield env


@pytest.fixture
async def local_env():
    async with await WorkflowEnvironment.start_local() as env:
        yield env


@pytest.fixture
def ticket() -> dict:
    return {
        "key": "HOOK-102",
        "summary": "Sign webhook payloads with HMAC-SHA256",
        "description": "Receivers cannot verify a payload.",
        "type": "Story",
        "priority": "Medium",
        "labels": ["webhooks"],
        "acceptance_criteria": ["Header is the hex HMAC of the raw body"],
    }


@pytest.fixture
def eventually():
    async def wait(check, timeout_s: float = 10.0):
        deadline = asyncio.get_running_loop().time() + timeout_s
        while True:
            value = await check()
            if value:
                return value
            if asyncio.get_running_loop().time() > deadline:
                raise AssertionError("condition not met in time")
            await asyncio.sleep(0.2)

    return wait
