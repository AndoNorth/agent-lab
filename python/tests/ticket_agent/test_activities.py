import pytest
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient
from ticket_agent.activities import Activities


class RecordingClient(FakeIntegrationClient):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.timeouts: list[float | None] = []

    async def call(self, name, payload, timeout_s=None):
        self.timeouts.append(timeout_s)
        return await super().call(name, payload, timeout_s)


async def run(fn, *args):
    return await ActivityEnvironment().run(fn, *args)


async def test_llm_plan_calls_n8n_with_the_feedback_and_a_long_timeout(ticket, n8n_results):
    n8n = RecordingClient(results=n8n_results)

    result = await run(Activities(n8n, 0).llm_plan, ticket, "too vague", 4_000)

    assert n8n.calls == [("llm-plan", {"ticket": ticket, "feedback": "too vague", "max_tokens": 4_000})]
    assert n8n.timeouts == [55.0]
    assert "too vague" in result["plan_md"]


async def test_llm_implement_calls_n8n_with_the_plan_and_feedback(ticket, n8n_results):
    n8n = RecordingClient(results=n8n_results)

    result = await run(Activities(n8n, 0).llm_implement, ticket, "## Plan", "missing tests", 9_000)

    assert n8n.calls == [
        ("llm-implement", {"ticket": ticket, "plan_md": "## Plan", "feedback": "missing tests", "max_tokens": 9_000})
    ]
    assert result["files_changed"][0]["path"] == "src/app.py"


@pytest.mark.parametrize(
    ("method", "args", "bad", "missing"),
    [
        ("llm_plan", lambda t: (t, None, 100), {"plan_md": "x", "confidence": 1}, "usage"),
        ("llm_implement", lambda t: (t, "plan", None, 100), {"summary": "x", "usage": {}}, "diff"),
    ],
)
async def test_a_llm_payload_missing_fields_is_non_retryable(ticket, method, args, bad, missing):
    name = "llm-plan" if method == "llm_plan" else "llm-implement"
    acts = Activities(FakeIntegrationClient(results={name: bad}), 0)

    with pytest.raises(ApplicationError) as excinfo:
        await run(getattr(acts, method), *args(ticket))

    assert excinfo.value.non_retryable
    assert missing in str(excinfo.value)


@pytest.mark.parametrize(("status", "retryable"), [(500, True), (504, True), (429, True), (400, False)])
async def test_llm_errors_keep_their_retry_classification(ticket, status, retryable):
    acts = Activities(FakeIntegrationClient(error=IntegrationError(status, "boom", retryable)), 0)

    with pytest.raises(ApplicationError) as excinfo:
        await run(acts.llm_plan, ticket, None, 100)

    assert excinfo.value.non_retryable is (not retryable)


async def test_open_mr_is_the_same_mr_for_a_run_and_only_a_new_diff_makes_a_new_commit():
    acts = Activities(FakeIntegrationClient(), 0)
    args = ("run-HOOK-102-aaaaaaaa", "HOOK-102", "title", "desc")

    first = await run(acts.open_mr, *args, "+one\n")
    again = await run(acts.open_mr, *args, "+one\n")
    changed = await run(acts.open_mr, *args, "+two\n")
    other_run = await run(acts.open_mr, "run-HOOK-102-bbbbbbbb", *args[1:], "+one\n")

    assert first == again
    assert changed["web_url"] == first["web_url"] and changed["mr_iid"] == first["mr_iid"]
    assert changed["commit_sha"] != first["commit_sha"]
    assert first["branch"] == "agent/HOOK-102-aaaaaaaa"
    assert other_run["web_url"] != first["web_url"]
