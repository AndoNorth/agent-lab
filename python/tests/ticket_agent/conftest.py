import asyncio

import pytest
from temporalio.testing import WorkflowEnvironment

# What the two sessions of one real run reported: Claude Code on Haiku 5.5 at low effort, on a small ticket, through
# the dispatch host. The plan session alone spent more than the 100k preset's old plan share.
REAL_PLAN_SESSION_USAGE = {
    "input_tokens": 4,
    "output_tokens": 2_195,
    "cache_read_tokens": 11_080,
    "cache_creation_tokens": 5_094,
    "model": "haiku",
}
REAL_IMPLEMENT_SESSION_USAGE = {
    "input_tokens": 6,
    "output_tokens": 1_566,
    "cache_read_tokens": 22_727,
    "cache_creation_tokens": 7_233,
    "model": "haiku",
}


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
        "id": "HOOK-102",
        "key": "HOOK-102",
        "title": "Sign webhook payloads with HMAC-SHA256",
        "body": "Receivers cannot verify a payload.",
        "url": "https://example.test/HOOK-102",
        "status": "ready",
        "labels": ["webhooks"],
        "acceptance_criteria": ["Header is the hex HMAC of the raw body"],
        "type": "Story",
        "priority": "Medium",
    }


@pytest.fixture
def digest() -> dict:
    return {
        "default_branch": "main",
        "files": ["README.md", "src/acme/webhooks.py"],
        "readme": "# acme",
        "snippets": [{"path": "src/acme/webhooks.py", "text": "def send(): ..."}],
    }


@pytest.fixture
def n8n_results(ticket, digest) -> dict:
    """Canned answers for every port operation. The plan one echoes the feedback, so a re-plan differs."""
    usage = {"input_tokens": 900, "output_tokens": 600, "model": "mock/fixed"}

    def plan(payload: dict) -> dict:
        feedback = payload["feedback"]
        plan_md = f"## Plan\n1. Do it\n2. Address: {feedback}" if feedback else "## Plan\n1. Do it"
        return {"outcome": "plan", "plan_md": plan_md, "confidence": 0.9, "usage": usage}

    def open_mr(payload: dict) -> dict:
        return {
            "id": "17",
            "url": "https://example.test/pull/17",
            "branch": payload["branch"],
            "base": "main",
            "title": payload["title"],
            "state": "open",
            "head_sha": "abc123",
        }

    return {
        "tracker-get-issue": ticket,
        "tracker-set-status": lambda payload: {"status": payload["status"]},
        "tracker-comment": {"comment_id": "c1"},
        "codehost-get-digest": digest,
        "llm-plan": plan,
        "codehost-open-mr": open_mr,
        "codehost-comment-mr": {"comment_id": "m1"},
    }


@pytest.fixture
def job_result():
    """What the runner reports for a finished job. A callable takes the job so a rework differs."""

    def make(job: dict) -> dict:
        feedback = job["feedback"]
        round_no = job["job_id"].rsplit("-", 1)[1]
        return {
            "outcome": "done",
            "summary": f"Implements it ({feedback})" if feedback else "Implements it",
            "branch": job["repo"]["branch"],
            "commit_sha": "abc123",
            "commit_count": int(round_no),
            "files_changed": [{"path": "src/app.py", "additions": 24, "deletions": 3}],
            "usage": {
                "input_tokens": 2_400,
                "output_tokens": 1_600,
                "requests": 3,
                "model": "mock/fixed",
            },
        }

    return make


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


@pytest.fixture
def auto_contract():
    """Builds a spec for an invented retry-budget ticket: a must-ask decision and another, both rated 5, 4, 4, whose
    reasons cite a file line or only give an opinion."""

    def build(*, cites: bool) -> str:
        from agent_runner.spec import Option, Proposed, Ratings, SpecFactory
        from agent_runner.spec import build as build_spec

        def decision(did: str, reason: str, **kw) -> Proposed:
            return Proposed(
                id=did,
                title=f"Decision {did}",
                ratings=Ratings(impact=5, undo_cost=4, uncertainty=4),
                options=[Option(id="a", label="A"), Option(id="b", label="B")],
                recommended="a",
                reason=reason,
                **kw,
            )

        evidence = "Matches python/ticket_agent/workflows.py:41" if cites else "Seems nicer"
        spec = build_spec(
            [decision("d1", evidence, touches=True), decision("d2", evidence)],
            version=1,
            parent=None,
            template="decision-cards",
            destination="pipeline",
            summary="Add a retry budget.",
            factory=SpecFactory(
                domains=["ticket-agent"], profile="backend", validation="unit tests"
            ),
        )
        return spec.model_dump_json(exclude_none=True)

    return build
