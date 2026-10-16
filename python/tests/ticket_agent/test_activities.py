import asyncio

import pytest
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeIntegrationClient, FakeRunner
from ticket_agent.activities import Activities, hint_paths


class RecordingClient(FakeIntegrationClient):
    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.timeouts: list[float | None] = []

    async def call(self, name, payload, timeout_s=None):
        self.timeouts.append(timeout_s)
        return await super().call(name, payload, timeout_s)


def acts(n8n, runner=None, **kwargs) -> Activities:
    return Activities(n8n, n8n, n8n, runner or FakeRunner(), poll_interval_s=0, **kwargs)


async def run(fn, *args):
    return await ActivityEnvironment().run(fn, *args)


async def test_fetch_ticket_asks_the_tracker_port_by_id(ticket, n8n_results):
    n8n = RecordingClient(results=n8n_results)

    assert await run(acts(n8n).fetch_ticket, "HOOK-102") == ticket
    assert n8n.calls == [("tracker-get-issue", {"ticket_id": "HOOK-102"})]


async def test_the_activities_use_the_port_each_belongs_to(n8n_results):
    tracker, codehost, llm = (FakeIntegrationClient(results=n8n_results) for _ in range(3))
    a = Activities(tracker, codehost, llm, FakeRunner(), poll_interval_s=0)

    await run(a.sync_tracker_status, "7", "running")
    await run(a.comment_ticket, "7", "hi", "m")
    await run(a.get_digest, {"title": "t", "body": ""})
    await run(a.open_mr, "7", "agent/7-aaaaaaaa", "t", "b")
    await run(a.comment_mr, "17", "hi", "m")
    await run(a.llm_plan, "run-7-aaaaaaaa", {"title": "t"}, {"default_branch": "main"}, None, None, True, 100)

    assert [n for n, _ in tracker.calls] == ["tracker-set-status", "tracker-comment"]
    assert [n for n, _ in codehost.calls] == ["codehost-get-digest", "codehost-open-mr", "codehost-comment-mr"]
    assert [n for n, _ in llm.calls] == ["llm-plan"]


async def test_llm_plan_sends_the_digest_and_run_id_with_the_long_timeout(ticket, digest, n8n_results):
    n8n = RecordingClient(results=n8n_results)

    result = await run(acts(n8n, llm_timeout_s=295.0).llm_plan, "run-HOOK-102-aaaaaaaa", ticket, digest, "too vague", None, True, 4_000)

    assert n8n.calls == [
        ("llm-plan", {"run_id": "run-HOOK-102-aaaaaaaa", "ticket": ticket, "digest": digest, "feedback": "too vague", "answers": None, "allow_questions": True, "max_tokens": 4_000})
    ]
    assert n8n.timeouts == [295.0]
    assert "too vague" in result["plan_md"]


async def test_get_digest_sends_the_paths_the_ticket_names(n8n_results):
    n8n = RecordingClient(results=n8n_results)
    ticket = {"title": "Fix src/acme/billing.py", "body": "See docs/webhooks.md and also README.md."}

    await run(acts(n8n).get_digest, ticket)

    assert n8n.calls == [("codehost-get-digest", {"hint_paths": ["src/acme/billing.py", "docs/webhooks.md", "README.md"]})]


def test_hint_paths_ignores_urls_and_caps_the_list():
    ticket = {"title": "t", "body": "see https://example.com/a/b.html and " + " ".join(f"f{n}.py" for n in range(9))}

    paths = hint_paths(ticket)

    assert paths == ["f0.py", "f1.py", "f2.py", "f3.py", "f4.py"]


@pytest.mark.parametrize(
    ("name", "args", "bad", "missing"),
    [
        ("llm_plan", lambda t: ("r", t, {}, None, None, True, 100), {"outcome": "plan", "plan_md": "x", "confidence": 1}, "usage"),
        ("llm_plan", lambda t: ("r", t, {}, None, None, True, 100), {"outcome": "plan", "usage": {}}, "plan_md"),
        ("llm_plan", lambda t: ("r", t, {}, None, None, True, 100), {"outcome": "questions", "usage": {}}, "questions"),
        ("llm_plan", lambda t: ("r", t, {}, None, None, True, 100), {"outcome": "haiku", "usage": {}}, "haiku"),
        ("fetch_ticket", lambda t: ("HOOK-102",), {"id": "1", "key": "#1"}, "title"),
        ("open_mr", lambda t: ("1", "agent/1-aaaaaaaa", "t", "b"), {"id": "1", "branch": "x"}, "head_sha"),
        ("comment_ticket", lambda t: ("1", "b", "m"), {}, "comment_id"),
    ],
)
async def test_a_payload_missing_fields_is_non_retryable(ticket, name, args, bad, missing):
    port = {
        "llm_plan": "llm-plan", "fetch_ticket": "tracker-get-issue", "open_mr": "codehost-open-mr",
        "comment_ticket": "tracker-comment",
    }[name]
    a = acts(FakeIntegrationClient(results={port: bad}))

    with pytest.raises(ApplicationError) as excinfo:
        await run(getattr(a, name), *args(ticket))

    assert excinfo.value.non_retryable
    assert missing in str(excinfo.value)


@pytest.mark.parametrize(("status", "retryable"), [(500, True), (504, True), (429, True), (400, False)])
async def test_errors_keep_their_retry_classification(ticket, status, retryable):
    a = acts(FakeIntegrationClient(error=IntegrationError(status, "boom", retryable)))

    with pytest.raises(ApplicationError) as excinfo:
        await run(a.fetch_ticket, "HOOK-102")

    assert excinfo.value.non_retryable is (not retryable)


async def test_open_mr_passes_the_branch_title_and_body_to_the_code_host(n8n_results):
    n8n = RecordingClient(results=n8n_results)

    mr = await run(acts(n8n).open_mr, "HOOK-102", "agent/HOOK-102-aaaaaaaa", "title", "body")

    assert n8n.calls == [
        ("codehost-open-mr", {"ticket_id": "HOOK-102", "branch": "agent/HOOK-102-aaaaaaaa", "title": "title", "body": "body"})
    ]
    assert mr["url"] == "https://example.test/pull/17"


def job_args(**over):
    args = dict(
        run_id="run-HOOK-102-aaaaaaaa", job_id="run-HOOK-102-aaaaaaaa-implement-1", ticket={"id": "HOOK-102"},
        plan_md="## Plan", feedback=None, base="main", branch="agent/HOOK-102-aaaaaaaa", max_tokens=9_000,
    )
    args.update(over)
    return list(args.values())


async def test_implement_starts_the_job_polls_it_and_returns_the_result(job_result):
    runner = FakeRunner(job_result, polls_before_done=2)

    result = await run(acts(FakeIntegrationClient(), runner, harness_timeout_s=600.0).implement, *job_args())

    (job,) = runner.started
    assert job["job_id"] == "run-HOOK-102-aaaaaaaa-implement-1"
    assert job["repo"] == {"base": "main", "branch": "agent/HOOK-102-aaaaaaaa"}
    assert job["limits"] == {"max_tokens": 9_000, "timeout_s": 600.0}
    assert job["allow_questions"] is False
    assert result["outcome"] == "done"
    assert runner._polls["run-HOOK-102-aaaaaaaa-implement-1"] == 3


async def test_implement_returns_a_failed_job_as_a_result_not_an_exception():
    failed = {
        "outcome": "failed", "branch": "b", "commit_count": 0, "files_changed": [], "usage": {},
        "failure": {"reason": "timeout", "message": "took too long"},
    }

    result = await run(acts(FakeIntegrationClient(), FakeRunner(failed)).implement, *job_args())

    assert result["failure"]["reason"] == "timeout"


@pytest.mark.parametrize("state", ["lost", "cancelled"])
async def test_implement_raises_a_retryable_error_when_the_job_is_gone(state):
    runner = FakeRunner()

    async def get(job_id):
        return {"state": state}

    runner.get = get

    with pytest.raises(ApplicationError) as excinfo:
        await run(acts(FakeIntegrationClient(), runner).implement, *job_args())

    assert excinfo.value.type == "JobLost"
    assert not excinfo.value.non_retryable


async def test_implement_maps_runner_errors_to_their_retry_class():
    runner = FakeRunner()
    runner.error = IntegrationError(503, "runner down", True)

    with pytest.raises(ApplicationError) as excinfo:
        await run(acts(FakeIntegrationClient(), runner).implement, *job_args())

    assert not excinfo.value.non_retryable


async def test_cancelling_the_activity_cancels_the_job_on_the_runner():
    runner = FakeRunner(polls_before_done=10**9)
    a = acts(FakeIntegrationClient(), runner)
    a._poll_interval_s = 0.01

    task = asyncio.ensure_future(ActivityEnvironment().run(a.implement, *job_args()))
    while not runner.started:
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert runner.cancelled == ["run-HOOK-102-aaaaaaaa-implement-1"]


async def test_a_result_missing_fields_is_a_non_retryable_contract_error():
    runner = FakeRunner({"outcome": "done"})

    with pytest.raises(ApplicationError) as excinfo:
        await run(acts(FakeIntegrationClient(), runner).implement, *job_args())

    assert excinfo.value.non_retryable
    assert "branch" in str(excinfo.value)
