import httpx
import pytest

from agent_runner.secrets_client import SecretsClient


def client(handler) -> SecretsClient:
    return SecretsClient("http://wrapper:8100", "the-key", transport=httpx.MockTransport(handler))


async def test_redeem_posts_with_the_integration_key_header():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"value": "sk-ant-oat01-test"})

    assert await client(handler).redeem("h-1") == "sk-ant-oat01-test"

    (request,) = seen
    assert request.method == "POST" and request.url.path == "/secrets/h-1/redeem"
    assert request.headers["x-integration-key"] == "the-key"


async def test_a_spent_handle_redeems_to_none():
    assert (
        await client(lambda r: httpx.Response(404, json={"error": "not_found"})).redeem("h") is None
    )


async def test_a_server_error_raises_without_the_handle_in_the_message():
    with pytest.raises(RuntimeError) as err:
        await client(lambda r: httpx.Response(500)).redeem("secret-handle-value")

    assert "secret-handle-value" not in str(err.value)
