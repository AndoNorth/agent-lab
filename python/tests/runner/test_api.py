import time

import pytest
from fastapi.testclient import TestClient

from agent_runner.api import create_app
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager

from .conftest import PATCHES, request, remote_branches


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
    assert done["state"] == "done" and done["result"]["outcome"] == "done" and done["result"]["commit_count"] == 1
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
