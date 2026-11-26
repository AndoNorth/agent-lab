import httpx
import pytest

from n8n_integration.errors import IntegrationError
from n8n_integration.runner import RunnerClient


def client(handler) -> RunnerClient:
    return RunnerClient("http://runner", transport=httpx.MockTransport(handler))


async def test_a_refusing_runner_is_not_ready_and_says_why():
    refusal = {"status": "refused", "error": "subscription_guard", "message": "OAuth token set"}

    assert await client(lambda r: httpx.Response(503, json=refusal)).ready() == "OAuth token set"


async def test_a_healthy_or_unreachable_runner_does_not_block_a_start():
    def down(request):
        raise httpx.ConnectError("refused")

    assert await client(lambda r: httpx.Response(200, json={"status": "ok"})).ready() is None
    assert await client(down).ready() is None


async def test_a_guard_refusal_on_job_start_surfaces_the_runner_message():
    body = {"error": "subscription_guard", "message": "remove the token"}

    with pytest.raises(IntegrationError, match="remove the token"):
        await client(lambda r: httpx.Response(403, json=body)).start({"job_id": "j"})


async def test_trace_returns_the_entries_and_none_for_an_unknown_job():
    def handler(request):
        if request.url.path == "/jobs/j1/trace":
            return httpx.Response(200, json={"job_id": "j1", "entries": [{"seq": 1}]})
        return httpx.Response(404, json={"error": "not_found"})

    c = client(handler)
    assert await c.trace("j1") == [{"seq": 1}]
    assert await c.trace("nope") == []


async def test_artifacts_are_listed_read_and_written_with_the_artifact_key():
    seen = {}

    def handler(request):
        seen[request.method, request.url.path] = request
        if request.method == "PUT":
            return httpx.Response(201, json={"version": 1})
        if request.url.path == "/artifacts/r1":
            return httpx.Response(200, json={"run_id": "r1", "artifacts": [{"name": "spec.md"}]})
        if request.url.path == "/artifacts/r1/spec.md":
            return httpx.Response(200, json={"name": "spec.md", "content": "x"})
        return httpx.Response(404, json={"error": "not_found"})

    c = client(handler)

    assert await c.artifacts("r1") == [{"name": "spec.md"}]
    assert (await c.artifact("r1", "spec.md", 2))["content"] == "x"
    assert seen["GET", "/artifacts/r1/spec.md"].url.params["version"] == "2"
    assert await c.artifact("r1", "nope.md") is None
    await c.put_artifact("r1", "run.json", "{}", "end", "k", job_id="j")
    assert seen["PUT", "/artifacts/r1/run.json"].headers["x-artifact-key"] == "k"


async def test_a_refused_artifact_write_surfaces_the_runner_reason():
    refusal = httpx.Response(403, json={"error": "forbidden"})

    with pytest.raises(IntegrationError, match="403"):
        await client(lambda r: refusal).put_artifact("r1", "run.json", "{}", "end", "bad")
