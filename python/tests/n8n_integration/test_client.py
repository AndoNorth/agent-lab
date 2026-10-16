import httpx
import pytest

from n8n_integration.client import IntegrationClient
from n8n_integration.errors import IntegrationError


def make_client(handler) -> IntegrationClient:
    return IntegrationClient(
        "http://n8n/webhook/int", "secret", transport=httpx.MockTransport(handler)
    )


async def test_success_returns_json_and_sends_key_and_path():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers["x-integration-key"]
        seen["body"] = request.content
        return httpx.Response(200, json={"key": "HOOK-102"})

    result = await make_client(handler).call("tracker-get-issue", {"ticket_id": "HOOK-102"})

    assert result == {"key": "HOOK-102"}
    assert seen["url"] == "http://n8n/webhook/int/tracker-get-issue"
    assert seen["key"] == "secret"
    assert b"HOOK-102" in seen["body"]


async def test_list_results_are_returned():
    client = make_client(lambda request: httpx.Response(200, json=[{"key": "A-1"}]))
    assert await client.call("tracker-list-issues", {}) == [{"key": "A-1"}]


async def test_contract_error_body_is_used():
    body = {"error": {"status": 500, "retryable": True, "message": "boom"}}
    client = make_client(lambda request: httpx.Response(500, json=body))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert (exc.value.status, exc.value.retryable, exc.value.message) == (500, True, "boom")


async def test_retry_after_is_carried():
    body = {
        "error": {"status": 429, "retryable": True, "retry_after_s": 12, "message": "slow down"}
    }
    client = make_client(lambda request: httpx.Response(429, json=body))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert exc.value.retry_after_s == 12


async def test_plain_text_403_is_not_retryable():
    client = make_client(lambda request: httpx.Response(403, text="Authorization data is wrong!"))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert exc.value.status == 403
    assert exc.value.retryable is False
    assert "Authorization" in exc.value.message


async def test_5xx_without_contract_body_is_retryable():
    client = make_client(lambda request: httpx.Response(502, text="bad gateway"))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert exc.value.retryable is True


async def test_timeout_is_retryable_504():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow")

    with pytest.raises(IntegrationError) as exc:
        await make_client(handler).call("x", {})

    assert (exc.value.status, exc.value.retryable) == (504, True)


async def test_connect_error_is_retryable():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(IntegrationError) as exc:
        await make_client(handler).call("x", {})

    assert (exc.value.status, exc.value.retryable) == (503, True)


async def test_non_json_success_is_a_non_retryable_502():
    client = make_client(lambda request: httpx.Response(200, text="<html>"))

    with pytest.raises(IntegrationError) as exc:
        await client.call("x", {})

    assert (exc.value.status, exc.value.retryable) == (502, False)


def test_empty_key_is_rejected():
    with pytest.raises(ValueError):
        IntegrationClient("http://n8n", "")


async def test_a_call_can_override_the_client_timeout():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, json={})

    client = make_client(handler)
    await client.call("fast", {})
    await client.call("slow", {}, timeout_s=55.0)

    assert seen == [30.0, 55.0]


async def test_a_404_with_no_contract_body_is_a_retryable_503_because_the_webhook_is_inactive():
    client = make_client(
        lambda request: httpx.Response(404, json={"code": 404, "message": "not registered"})
    )

    with pytest.raises(IntegrationError) as exc:
        await client.call("tracker-get-issue", {})

    assert (exc.value.status, exc.value.retryable) == (503, True)


async def test_a_404_with_a_contract_body_stays_non_retryable():
    body = {"error": {"status": 404, "retryable": False, "message": "no such issue"}}
    client = make_client(lambda request: httpx.Response(404, json=body))

    with pytest.raises(IntegrationError) as exc:
        await client.call("tracker-get-issue", {})

    assert (exc.value.status, exc.value.retryable) == (404, False)


async def test_a_base_url_with_a_trailing_slash_and_a_local_backend_path_work():
    seen = []
    client = IntegrationClient(
        "http://local-backend:8300/tracker/",
        "k",
        transport=httpx.MockTransport(
            lambda request: seen.append(str(request.url)) or httpx.Response(200, json={})
        ),
    )

    await client.call("tracker-comment", {})

    assert seen == ["http://local-backend:8300/tracker/tracker-comment"]
