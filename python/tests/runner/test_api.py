import time

import pytest
from fastapi.testclient import TestClient

from agent_runner.api import create_app
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager

from .conftest import PATCHES, remote_branches, request


@pytest.fixture
def client(settings):
    with TestClient(create_app(JobManager(settings, FakeHarness(PATCHES)))) as client:
        yield client


def body(**kw) -> dict:
    return request(**kw).model_dump()


def wait_done(client, job_id: str) -> dict:
    for _ in range(500):
        state = client.get(f"/jobs/{job_id}").json()
        if state["state"] not in ("queued", "running"):
            return state
        time.sleep(0.02)
    raise AssertionError("job did not finish")


def test_start_poll_and_a_repeated_start_return_the_same_result(client, remote):
    started = client.post("/jobs", json=body())

    done = wait_done(client, "run-2-aaaaaaaa-implement-1")
    again = client.post("/jobs", json=body()).json()

    assert started.status_code == 202 and started.json()["job_id"] == "run-2-aaaaaaaa-implement-1"
    assert (
        done["state"] == "done"
        and done["result"]["outcome"] == "done"
        and done["result"]["commit_count"] == 1
    )
    assert again["state"] == "done" and again["result"] == done["result"]
    assert "agent/2-aaaaaaaa" in remote_branches(remote)


def test_an_unknown_job_is_404_for_get_and_delete(client):
    assert client.get("/jobs/nope").status_code == 404
    assert client.delete("/jobs/nope").status_code == 404
    assert client.get("/jobs/bad%20id").status_code == 404


@pytest.mark.parametrize(
    "patch",
    [
        {"repo": {"base": "main", "branch": "main"}},
        {"repo": {"base": "main", "branch": "agent/../x"}},
        {"repo": {"base": "-bad", "branch": "agent/a-b"}},
        {"job_id": "../../etc"},
        {"job_id": ""},
        {"limits": {"max_tokens": 0, "timeout_s": 10}},
    ],
)
def test_an_invalid_job_is_a_400(client, patch):
    assert client.post("/jobs", json={**body(), **patch}).status_code == 400


def test_delete_cancels_a_finished_job_idempotently(client):
    client.post("/jobs", json=body())
    wait_done(client, "run-2-aaaaaaaa-implement-1")

    assert client.delete("/jobs/run-2-aaaaaaaa-implement-1").json()["state"] == "done"


def test_the_trace_of_a_job_is_served_on_demand_in_the_neutral_shape(client):
    client.post("/jobs", json=body())
    done = wait_done(client, "run-2-aaaaaaaa-implement-1")

    trace = client.get("/jobs/run-2-aaaaaaaa-implement-1/trace").json()

    assert trace["job_id"] == "run-2-aaaaaaaa-implement-1"
    assert [
        (e["seq"], e["kind"], e["tool"], e["category"], e["ok"], e["ref"]) for e in trace["entries"]
    ] == [
        (1, "tool_call", "apply_patch", "edit", None, None),
        (2, "tool_result", "apply_patch", "edit", True, 1),
    ]
    assert (
        trace["entries"][0]["args"] == {"patch": "HOOK-102.patch"} and trace["entries"][0]["ts"] > 0
    )
    assert done["result"]["turns"] == 1 and done["result"]["tool_calls"] == 1


def test_the_trace_of_an_unknown_job_is_404(client):
    assert client.get("/jobs/nope/trace").status_code == 404
    assert client.get("/jobs/bad%20id/trace").status_code == 404


def test_a_runner_with_a_subscription_token_is_not_ready_and_refuses_every_job(settings):
    manager = JobManager(settings, FakeHarness(PATCHES), environ={"CLAUDE_CODE_OAUTH_TOKEN": "x"})
    with TestClient(create_app(manager)) as client:
        health = client.get("/healthz")
        started = client.post("/jobs", json=body())

    assert (
        health.status_code == 503
        and health.json()["error"] == "subscription_guard"
        and "subscription" in health.json()["message"]
    )
    assert started.status_code == 403 and started.json()["error"] == "subscription_guard"
    assert not settings.jobs_dir.exists() or not any(settings.jobs_dir.iterdir())


def test_a_clean_runner_is_ready(client):
    assert client.get("/healthz").json() == {"status": "ok"}


# Intent: the live route on the stand-in dispatch host has Claude models and no provider key (the run's own pasted token
# is what the host spends), so the runner must start without ANTHROPIC_API_KEY there, and only there.
def test_the_dispatch_harness_needs_no_provider_key_for_a_claude_model():
    from agent_runner.api import model_keys_to_check
    from providers.model import ModelConfigError, require_model_keys

    claude = "anthropic/claude-haiku-5-5"
    require_model_keys(model_keys_to_check("agent_runner.harness.hc_dispatch:factory", claude), {})
    with pytest.raises(ModelConfigError, match="needs ANTHROPIC_API_KEY"):
        require_model_keys(model_keys_to_check("claude_code", claude), {})
