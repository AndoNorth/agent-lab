import asyncio
import json

import pytest
from temporalio.exceptions import ApplicationError
from temporalio.testing import ActivityEnvironment

from agent_runner.harness.fake import GUARD_MESSAGE, GUARDED_COMMAND, UNLISTED_COMMAND
from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeGateway, FakeIntegrationClient, FakeRunner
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


async def test_fetch_ticket_fails_a_ticket_the_tracker_refuses_without_retrying(ticket):
    """Task goal: an issue by a non-collaborator never reaches the agent as a prompt, even if it got past the start."""
    reason = "Opened by drive-by-dev, who is not the repository owner, a member or a collaborator."
    n8n = RecordingClient(results={"tracker-get-issue": {**ticket, "start_refusal": reason}})

    with pytest.raises(ApplicationError) as failed:
        await run(acts(n8n).fetch_ticket, "HOOK-102")

    assert failed.value.non_retryable and failed.value.type == "TicketRefused"
    assert reason in str(failed.value)


async def test_the_activities_use_the_port_each_belongs_to(n8n_results):
    tracker, codehost, llm = (FakeIntegrationClient(results=n8n_results) for _ in range(3))
    a = Activities(tracker, codehost, llm, FakeRunner(), poll_interval_s=0)

    await run(a.sync_tracker_status, "7", "running")
    await run(a.comment_ticket, "7", "hi", "m")
    await run(a.get_digest, {"title": "t", "body": ""})
    await run(a.open_mr, "7", "agent/7-aaaaaaaa", "t", "b")
    await run(a.comment_mr, "17", "hi", "m")
    await run(
        a.llm_plan,
        "run-7-aaaaaaaa",
        {"title": "t"},
        {"default_branch": "main"},
        None,
        None,
        True,
        100,
    )

    assert [n for n, _ in tracker.calls] == ["tracker-set-status", "tracker-comment"]
    assert [n for n, _ in codehost.calls] == [
        "codehost-get-digest",
        "codehost-open-mr",
        "codehost-comment-mr",
    ]
    assert [n for n, _ in llm.calls] == ["llm-plan"]


async def test_llm_plan_sends_the_digest_and_run_id_with_the_long_timeout(
    ticket, digest, n8n_results
):
    n8n = RecordingClient(results=n8n_results)

    result = await run(
        acts(n8n, llm_timeout_s=295.0).llm_plan,
        "run-HOOK-102-aaaaaaaa",
        ticket,
        digest,
        "too vague",
        None,
        True,
        4_000,
    )

    assert n8n.calls == [
        (
            "llm-plan",
            {
                "run_id": "run-HOOK-102-aaaaaaaa",
                "job_id": None,
                "ticket": ticket,
                "digest": digest,
                "feedback": "too vague",
                "answers": None,
                "allow_questions": True,
                "max_tokens": 4_000,
            },
        )
    ]
    assert n8n.timeouts == [295.0]
    assert "too vague" in result["plan_md"]


async def test_get_digest_sends_the_paths_the_ticket_names(n8n_results):
    n8n = RecordingClient(results=n8n_results)
    ticket = {
        "title": "Fix src/acme/billing.py",
        "body": "See docs/webhooks.md and also README.md.",
    }

    await run(acts(n8n).get_digest, ticket)

    assert n8n.calls == [
        (
            "codehost-get-digest",
            {"hint_paths": ["src/acme/billing.py", "docs/webhooks.md", "README.md"]},
        )
    ]


def test_hint_paths_ignores_urls_and_caps_the_list():
    ticket = {
        "title": "t",
        "body": "see https://example.com/a/b.html and " + " ".join(f"f{n}.py" for n in range(9)),
    }

    paths = hint_paths(ticket)

    assert paths == ["f0.py", "f1.py", "f2.py", "f3.py", "f4.py"]


@pytest.mark.parametrize(
    ("name", "args", "bad", "missing"),
    [
        (
            "llm_plan",
            lambda t: ("r", t, {}, None, None, True, 100),
            {"outcome": "plan", "plan_md": "x", "confidence": 1},
            "usage",
        ),
        (
            "llm_plan",
            lambda t: ("r", t, {}, None, None, True, 100),
            {"outcome": "plan", "usage": {}},
            "plan_md",
        ),
        (
            "llm_plan",
            lambda t: ("r", t, {}, None, None, True, 100),
            {"outcome": "questions", "usage": {}},
            "questions",
        ),
        (
            "llm_plan",
            lambda t: ("r", t, {}, None, None, True, 100),
            {"outcome": "haiku", "usage": {}},
            "haiku",
        ),
        ("fetch_ticket", lambda t: ("HOOK-102",), {"id": "1", "key": "#1"}, "title"),
        (
            "open_mr",
            lambda t: ("1", "agent/1-aaaaaaaa", "t", "b"),
            {"id": "1", "branch": "x"},
            "head_sha",
        ),
        ("comment_ticket", lambda t: ("1", "b", "m"), {}, "comment_id"),
    ],
)
async def test_a_payload_missing_fields_is_non_retryable(ticket, name, args, bad, missing):
    port = {
        "llm_plan": "llm-plan",
        "fetch_ticket": "tracker-get-issue",
        "open_mr": "codehost-open-mr",
        "comment_ticket": "tracker-comment",
    }[name]
    a = acts(FakeIntegrationClient(results={port: bad}))

    with pytest.raises(ApplicationError) as excinfo:
        await run(getattr(a, name), *args(ticket))

    assert excinfo.value.non_retryable
    assert missing in str(excinfo.value)


@pytest.mark.parametrize(
    ("status", "retryable"), [(500, True), (504, True), (429, True), (400, False)]
)
async def test_errors_keep_their_retry_classification(ticket, status, retryable):
    a = acts(FakeIntegrationClient(error=IntegrationError(status, "boom", retryable)))

    with pytest.raises(ApplicationError) as excinfo:
        await run(a.fetch_ticket, "HOOK-102")

    assert excinfo.value.non_retryable is (not retryable)


async def test_open_mr_passes_the_branch_title_and_body_to_the_code_host(n8n_results):
    n8n = RecordingClient(results=n8n_results)

    mr = await run(acts(n8n).open_mr, "HOOK-102", "agent/HOOK-102-aaaaaaaa", "title", "body")

    assert n8n.calls == [
        (
            "codehost-open-mr",
            {
                "ticket_id": "HOOK-102",
                "branch": "agent/HOOK-102-aaaaaaaa",
                "title": "title",
                "body": "body",
            },
        )
    ]
    assert mr["url"] == "https://example.test/pull/17"


def job_args(**over):
    args = dict(
        run_id="run-HOOK-102-aaaaaaaa",
        job_id="run-HOOK-102-aaaaaaaa-implement-1",
        ticket={"id": "HOOK-102"},
        plan_md="## Plan",
        feedback=None,
        base="main",
        branch="agent/HOOK-102-aaaaaaaa",
        max_tokens=9_000,
    )
    args.update(over)
    return list(args.values())


async def test_implement_starts_the_job_polls_it_and_returns_the_result(job_result):
    runner = FakeRunner(job_result, polls_before_done=2)

    result = await run(
        acts(FakeIntegrationClient(), runner, harness_timeout_s=600.0).implement, *job_args()
    )

    (job,) = runner.started
    assert job["job_id"] == "run-HOOK-102-aaaaaaaa-implement-1"
    assert job["repo"] == {"base": "main", "branch": "agent/HOOK-102-aaaaaaaa"}
    assert job["limits"] == {"max_tokens": 9_000, "timeout_s": 600.0}
    assert job["allow_questions"] is False
    assert result["outcome"] == "done"
    assert runner._polls["run-HOOK-102-aaaaaaaa-implement-1"] == 3


async def test_implement_returns_a_failed_job_as_a_result_not_an_exception():
    failed = {
        "outcome": "failed",
        "branch": "b",
        "commit_count": 0,
        "files_changed": [],
        "usage": {},
        "failure": {"reason": "timeout", "message": "took too long"},
    }

    result = await run(acts(FakeIntegrationClient(), FakeRunner(failed)).implement, *job_args())

    assert result["failure"]["reason"] == "timeout"


# What the runner puts on a `sim:refusal` ticket's implement job, see agent_runner.harness.fake.
REFUSALS = [
    {"rule": "guard:--no-preserve-root", "input": GUARDED_COMMAND, "message": GUARD_MESSAGE},
    {
        "rule": "allow:Bash(npm)",
        "input": UNLISTED_COMMAND,
        "message": "Permission to use Bash has been denied.",
    },
]


def stored_events(runner: FakeRunner) -> list[tuple]:
    body = json.loads(runner.stored["run-HOOK-102-aaaaaaaa"]["workspace-events.json"]["content"])
    return [(e["rule"], e["job_id"], e["step"], e["input"], e["message"]) for e in body["events"]]


async def test_a_jobs_example_refusals_go_to_the_runs_workspace_events_and_not_to_the_workflow(
    job_result,
):
    """Metrics story 6 (#194): the worker stores each job's example refusals, and the workflow never holds the texts."""
    runner = FakeRunner(lambda job: {**job_result(job), "refusal_examples": REFUSALS})

    result = await run(
        acts(FakeIntegrationClient(), runner, artifact_key="k").implement, *job_args()
    )

    assert "refusal_examples" not in result
    job = "run-HOOK-102-aaaaaaaa-implement-1"
    assert stored_events(runner) == [
        ("guard:--no-preserve-root", job, "implement", GUARDED_COMMAND, GUARD_MESSAGE),
        ("allow:Bash(npm)", job, "implement", UNLISTED_COMMAND, REFUSALS[1]["message"]),
    ]


async def test_a_retried_job_replaces_its_own_workspace_events_and_keeps_the_other_jobs(
    job_result,
):
    runner = FakeRunner(lambda job: {**job_result(job), "refusal_examples": REFUSALS[:1]})
    implement = acts(FakeIntegrationClient(), runner, artifact_key="k").implement

    for job_id in ("implement-1", "implement-2", "implement-2"):
        await run(implement, *job_args(job_id=f"run-HOOK-102-aaaaaaaa-{job_id}"))

    assert [(rule, job) for rule, job, *_ in stored_events(runner)] == [
        ("guard:--no-preserve-root", "run-HOOK-102-aaaaaaaa-implement-1"),
        ("guard:--no-preserve-root", "run-HOOK-102-aaaaaaaa-implement-2"),
    ]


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


RUN = "run-HOOK-102-aaaaaaaa"
JOB = f"{RUN}-plan-1"


def plan_args(ticket, digest, job_id=JOB):
    return (RUN, ticket, digest, None, None, True, 4_000, job_id)


def failing(error):
    def fail(_payload):
        raise error

    return fail


async def test_a_plan_call_sets_the_allowance_once_and_reports_the_ledger_as_usage(
    ticket, digest, n8n_results
):
    gateway = FakeGateway()
    gateway.spend(JOB, 3_000, 700)
    result = await run(
        acts(FakeIntegrationClient(results=n8n_results), gateway=gateway).llm_plan,
        *plan_args(ticket, digest),
    )

    assert gateway.allowances == {JOB: 4_000}
    assert result["usage"] == {"input_tokens": 3_000, "output_tokens": 700, "model": "mock/fixed"}


async def test_a_plan_call_the_gateway_refuses_with_402_is_a_budget_outcome(
    ticket, digest, n8n_results
):
    gateway = FakeGateway()
    gateway.spend(JOB, 3_900, 100)
    n8n_results["llm-plan"] = failing(IntegrationError(402, "allowance spent", False))

    result = await run(
        acts(FakeIntegrationClient(results=n8n_results), gateway=gateway).llm_plan,
        *plan_args(ticket, digest),
    )

    assert result == {
        "outcome": "budget",
        "usage": {"input_tokens": 3_900, "output_tokens": 100, "model": None},
    }


async def test_a_plan_call_makes_no_model_call_while_the_shared_limit_is_in_force(
    ticket, digest, n8n_results
):
    gateway = FakeGateway()
    gateway.blocked_until = "2030-01-01T00:00:00+00:00"
    n8n = FakeIntegrationClient(results=n8n_results)

    with pytest.raises(ApplicationError) as excinfo:
        await run(acts(n8n, gateway=gateway).llm_plan, *plan_args(ticket, digest))

    assert (excinfo.value.type, excinfo.value.non_retryable, excinfo.value.details) == (
        "LlmRateLimited",
        True,
        ("2030-01-01T00:00:00+00:00",),
    )
    assert n8n.calls == []


async def test_a_429_pauses_only_when_the_gateway_status_shows_the_limit(
    ticket, digest, n8n_results
):
    gateway = FakeGateway()
    n8n_results["llm-plan"] = failing(IntegrationError(429, "slow down", True, 7))

    with pytest.raises(ApplicationError) as queue_full:
        await run(
            acts(FakeIntegrationClient(results=n8n_results), gateway=gateway).llm_plan,
            *plan_args(ticket, digest),
        )
    assert queue_full.value.type != "LlmRateLimited" and not queue_full.value.non_retryable

    # The limit comes into force while the call is in flight, as it does when another run spends the window.
    original = n8n_results["llm-plan"]

    def limited(payload):
        gateway.blocked_until = "2030-01-01T00:00:00+00:00"
        return original(payload)

    n8n_results["llm-plan"] = limited
    with pytest.raises(ApplicationError) as limit:
        await run(
            acts(FakeIntegrationClient(results=n8n_results), gateway=gateway).llm_plan,
            *plan_args(ticket, digest),
        )
    assert limit.value.type == "LlmRateLimited"


async def test_a_gateway_that_is_down_is_a_retryable_failure_not_a_stop(
    ticket, digest, n8n_results
):
    gateway = FakeGateway()
    gateway.error = IntegrationError(503, "cannot reach the inference gateway", True)

    with pytest.raises(ApplicationError) as excinfo:
        await run(
            acts(FakeIntegrationClient(results=n8n_results), gateway=gateway).llm_plan,
            *plan_args(ticket, digest),
        )

    assert not excinfo.value.non_retryable


async def test_implement_sets_its_allowance_and_takes_the_ledger_over_the_harness_report(
    job_result,
):
    gateway = FakeGateway()
    gateway.spend("job-1", 10_000, 2_000, estimated=True)
    runner = FakeRunner(job_result)

    result = await run(
        acts(FakeIntegrationClient(), runner, gateway=gateway).implement,
        RUN,
        "job-1",
        {},
        "plan",
        None,
        "main",
        "agent/x",
        50_000,
    )

    assert gateway.allowances == {"job-1": 50_000}
    assert result["usage"] == {
        "input_tokens": 10_000,
        "output_tokens": 2_000,
        "requests": 3,
        "model": "mock/fixed",
        "estimated": True,
    }


async def test_an_interrupted_rate_limit_result_carries_when_the_limit_lifts():
    gateway = FakeGateway()
    gateway.blocked_until = "2030-01-01T00:00:00+00:00"
    result = {
        "outcome": "interrupted",
        "branch": "b",
        "commit_count": 0,
        "files_changed": [],
        "failure": {"reason": "rate_limit", "message": "limit"},
        "usage": {"input_tokens": 1, "output_tokens": 1},
    }

    # The gateway says blocked before the job starts, so the guard raises. Clear it for the start and set it after.
    class Late(FakeRunner):
        async def get(self, job_id):
            gateway.blocked_until = "2030-01-01T00:00:00+00:00"
            return await super().get(job_id)

    gateway.blocked_until = None
    done = await run(
        acts(FakeIntegrationClient(), Late(result), gateway=gateway).implement,
        RUN,
        "job-1",
        {},
        "plan",
        None,
        "main",
        "agent/x",
        5_000,
    )

    assert done["blocked_until"] == "2030-01-01T00:00:00+00:00"


async def test_the_read_only_result_of_a_write_is_a_valid_answer():
    result = {"read_only": True, "applied": False, "message": "read-only"}
    acts = Activities(
        FakeIntegrationClient(results={"tracker-set-status": result, "tracker-comment": result}),
        FakeIntegrationClient(),
        FakeIntegrationClient(),
        FakeRunner({}),
    )

    assert await acts.sync_tracker_status("STX-1", "running") == result
    assert await acts.comment_ticket("STX-1", "body", "marker") == result


async def test_a_read_only_ticket_missing_its_fields_is_still_invalid():
    acts = Activities(
        FakeIntegrationClient(results={"tracker-get-issue": {"read_only": True, "body": "b"}}),
        FakeIntegrationClient(),
        FakeIntegrationClient(),
        FakeRunner({}),
    )

    with pytest.raises(ApplicationError, match="missing"):
        await acts.fetch_ticket("STX-1")


async def test_implement_passes_the_secret_handle_and_model_to_the_runner_job(job_result):
    runner = FakeRunner(job_result)

    await run(
        acts(FakeIntegrationClient(), runner).implement,
        *job_args(),
        None,
        False,
        "h-1",
        "opus",
    )

    (job,) = runner.started
    assert job["secret_handle"] == "h-1" and job["claude_model"] == "opus"


def plan_job_result(**over):
    result = {
        "outcome": "done",
        "branch": "b",
        "commit_count": 0,
        "files_changed": [],
        "usage": {"input_tokens": 1, "output_tokens": 2},
        "plan": {"outcome": "plan", "plan_md": "## P", "confidence": "high"},
    }
    return {**result, **over}


def session_args():
    return [
        "run-1",
        "run-1-plan-1",
        {"id": "1"},
        {"default_branch": "main"},
        None,
        None,
        False,
        500,
        "h",
    ]


async def test_plan_session_runs_a_plan_job_and_returns_the_plan_shape():
    runner = FakeRunner(plan_job_result())
    result = await run(acts(FakeIntegrationClient(), runner).plan_session, *session_args())

    assert result == {
        "outcome": "plan",
        "plan_md": "## P",
        "confidence": 0.9,
        "usage": {"input_tokens": 1, "output_tokens": 2},
    }
    (job,) = runner.started
    assert job["kind"] == "plan" and job["secret_handle"] == "h"
    assert job["digest"] == {"default_branch": "main"} and job["repo"]["branch"].startswith(
        "agent/"
    )


async def test_plan_session_failure_is_a_non_retryable_error_without_secrets():
    failed = plan_job_result(
        outcome="failed", plan=None, failure={"reason": "harness_error", "message": "boom"}
    )
    with pytest.raises(ApplicationError) as err:
        await run(acts(FakeIntegrationClient(), FakeRunner(failed)).plan_session, *session_args())
    assert err.value.non_retryable and "boom" in str(err.value)


async def test_plan_session_budget_interrupt_is_a_budget_outcome():
    interrupted = plan_job_result(
        outcome="interrupted", plan=None, failure={"reason": "budget", "message": "spent"}
    )
    result = await run(
        acts(FakeIntegrationClient(), FakeRunner(interrupted)).plan_session, *session_args()
    )
    assert result["outcome"] == "budget"


@pytest.mark.parametrize(
    ("given", "want"),
    [
        ("high", 0.9),
        ("Medium", 0.6),
        ("low", 0.3),
        ("0.75", 0.75),
        ("7", 1.0),
        ("-2", 0.0),
        (0, 0.0),
        ("nan", 0.6),
        ("garbage", 0.6),
        (None, 0.6),
        ([1], 0.6),
        (True, 0.6),
        (10**400, 1.0),
        (-(10**400), 0.0),
        ("9" * 400, 1.0),
        (1, 1.0),
    ],
)
async def test_plan_session_maps_confidence_to_a_number(given, want):
    plan = {"outcome": "plan", "plan_md": "## P", "confidence": given}
    runner = FakeRunner(plan_job_result(plan=plan))
    result = await run(acts(FakeIntegrationClient(), runner).plan_session, *session_args())
    assert result["confidence"] == want


# What each read-only session activity is called with, and what its runner job ends with when it finishes.
_SESSIONS = {
    "plan_session": (
        session_args(),
        {"plan": {"outcome": "plan", "plan_md": "## P", "confidence": "high"}},
    ),
    "investigate": (
        ["run-1", "run-1-investigate-1", {"id": "1"}, None, 500, "h"],
        {"artifact": {"name": "investigation.md", "version": 1, "sha256": "s", "head": {}}},
    ),
    "shape": (
        ["run-1", "run-1-shape-1", {"id": "1"}, False, 500, "h"],
        {"artifacts": [{"name": "decisions.json", "version": 1, "sha256": "s", "head": {}}]},
    ),
}


@pytest.mark.parametrize("name", list(_SESSIONS))
@pytest.mark.parametrize(
    "ending",
    [
        {"outcome": "done"},
        {"outcome": "interrupted", "failure": {"reason": "budget", "message": "spent"}},
    ],
)
async def test_a_read_only_session_keeps_the_jobs_turns_and_tool_calls(name, ending):
    """A plan row showed no turns or tool calls though its trace held two calls, because the activity dropped them.

    The counts are a real plan session's: three model turns, a Glob and a Read."""
    args, product = _SESSIONS[name]
    runner = FakeRunner(plan_job_result(**product, **ending, turns=3, tool_calls=2))

    result = await run(getattr(acts(FakeIntegrationClient(), runner), name), *args)

    assert (result["turns"], result["tool_calls"]) == (3, 2)


async def test_implement_passes_the_reasoning_effort_to_the_runner_job(job_result):
    runner = FakeRunner(job_result)

    await run(
        acts(FakeIntegrationClient(), runner).implement,
        *job_args(),
        None,
        False,
        "h-1",
        "opus",
        None,
        "high",
    )

    (job,) = runner.started
    assert job["claude_effort"] == "high"


async def test_revoke_secret_deletes_the_handle_at_the_wrapper(monkeypatch):
    import httpx

    from ticket_agent import activities as mod

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, request.url.path, request.headers["x-integration-key"]))
        return httpx.Response(204)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        mod.httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(handler), **kw)
    )
    acts = Activities(None, None, None, None, wrapper_url="http://wrapper:8100/", wrapper_key="k")
    assert await acts.revoke_secret("h-1") is True
    assert seen == [("DELETE", "/secrets/h-1", "k")]
    assert await Activities(None, None, None, None).revoke_secret("h-1") is False


async def test_an_own_token_job_ignores_the_shared_limit_and_sets_no_allowance(job_result):
    gateway = FakeGateway()
    gateway.blocked_until = "2030-01-01T00:00:00+00:00"
    runner = FakeRunner(job_result)

    await run(
        acts(FakeIntegrationClient(), runner, gateway=gateway).implement,
        *job_args(),
        None,
        False,
        "h-1",
        "opus",
    )

    assert len(runner.started) == 1
    assert gateway.allowances == {}
    assert not [c for c in gateway.calls if c[0] == "status"]


# --- the spec gate reads spec.json (Interactive speccing, piece 1; docs/system-design/speccing-session.md) -------------

RUN = "run-STX-1-aaaaaaaa"


def contract(*, must_ask_open: bool) -> str:
    from agent_runner.spec import Option, Proposed, Ratings, SpecFactory
    from agent_runner.spec import build as build_spec

    decision = Proposed(
        id="d1",
        title="Where the retry budget is counted",
        ratings=Ratings(impact=5, undo_cost=4, uncertainty=4),
        options=[Option(id="per-run", label="Per run"), Option(id="per-hook", label="Per hook")],
        recommended="per-hook",
        reason="A shared budget lets one noisy hook starve the rest.",
        touches=must_ask_open,
    )
    spec = build_spec(
        [decision],
        version=1,
        parent=None,
        template="decision-cards",
        destination="pipeline",
        summary="Add a retry budget to the hook dispatcher.",
        factory=SpecFactory(domains=["ticket-agent"], profile="backend", validation="unit tests"),
        scope=["python/ticket_agent/"],
    )
    return spec.model_dump_json(exclude_none=True)


async def test_check_spec_reads_spec_json_and_hands_implement_its_rendering():
    runner = FakeRunner()
    runner.stored[RUN] = {
        "spec.json": {"name": "spec.json", "version": 1, "content": contract(must_ask_open=False)}
    }

    checked = await run(acts(None, runner).check_spec, RUN, 1)

    assert checked["problems"] == []
    assert "## Summary\n\nAdd a retry budget to the hook dispatcher." in checked["plan_md"]
    assert "- python/ticket_agent/" in checked["plan_md"]


async def test_check_spec_blocks_approval_while_a_must_ask_decision_is_open():
    runner = FakeRunner()
    runner.stored[RUN] = {
        "spec.json": {"name": "spec.json", "version": 1, "content": contract(must_ask_open=True)}
    }

    checked = await run(acts(None, runner).check_spec, RUN, 1)

    assert checked["problems"] == ["must-ask decision d1 is not answered"]


# --- auto mode's review (Interactive speccing, piece 3) ---------------------------------------------------------


def auto_acts(runner) -> Activities:
    return Activities(None, None, None, runner, artifact_key="k")


async def test_auto_review_accepts_at_the_threshold_and_the_agent_answers_the_must_ask_decision(
    auto_contract,
):
    runner = FakeRunner()
    runner.stored[RUN] = {"spec.json": {"version": 1, "content": auto_contract(cites=True)}}

    result = await run(auto_acts(runner).auto_review, RUN, 1)

    assert (result["accepted"], result["confidence"]) == (True, 1.0)
    assert result["answered"] == ["d1", "d2"]
    answers = next(json.loads(p["content"]) for p in runner.puts if p["name"] == "answers.json")
    assert {(a["decision_id"], a["answered_by"]) for a in answers["answers"]} == {
        ("d1", "agent"),
        ("d2", "agent"),
    }
    spec = json.loads(next(p["content"] for p in runner.puts if p["name"] == "spec.json"))
    assert spec["version"] == 2 and spec["auto"]["turns"] == 1
    assert [d["status"] for d in spec["decisions"]] == ["closed", "closed"]


async def test_auto_review_below_the_threshold_answers_only_what_no_must_ask_mark_reserves(
    auto_contract,
):
    runner = FakeRunner()
    runner.stored[RUN] = {"spec.json": {"version": 1, "content": auto_contract(cites=False)}}

    result = await run(auto_acts(runner).auto_review, RUN, 1)

    assert (result["accepted"], result["confidence"]) == (False, 0.0)
    assert result["answered"] == ["d2"] and result["gaps"] == ["d1", "d2"]
    assert [p["name"] for p in runner.puts] == ["answers.json"]
