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
def n8n_results(ticket) -> dict:
    """Canned n8n answers. The LLM ones echo the feedback they were given, so a reworked result differs."""
    usage = {"input_tokens": 900, "output_tokens": 600}
    rate_limit = {"tokens_remaining": None, "tokens_reset_at": None}

    def plan(payload: dict) -> dict:
        feedback = payload["feedback"]
        plan_md = f"## Plan\n1. Do it\n2. Address: {feedback}" if feedback else "## Plan\n1. Do it"
        return {"plan_md": plan_md, "confidence": 0.9, "usage": usage, "rate_limit": rate_limit}

    def implement(payload: dict) -> dict:
        feedback = payload["feedback"]
        return {
            "summary": f"Implements it ({feedback})" if feedback else "Implements it",
            "files_changed": [{"path": "src/app.py", "additions": 24, "deletions": 3}],
            "diff": f"+# change {feedback}\n",
            "usage": {"input_tokens": 2_400, "output_tokens": 1_600},
            "rate_limit": rate_limit,
        }

    return {"jira-get-issue": ticket, "llm-plan": plan, "llm-implement": implement}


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
