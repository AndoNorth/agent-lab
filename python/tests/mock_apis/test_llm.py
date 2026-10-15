import json

import httpx
import pytest
from fastapi.testclient import TestClient

from mock_apis.app import create_app

CHAT = "/llm/v1/messages"
PLAN_REQUEST = {
    "system": "You plan.",
    "messages": [{"role": "user", "content": "Ticket HOOK-102"}],
    "max_tokens": 300,
}


class FakeOllama:
    """Records what the mock sends to Ollama and answers like /api/chat."""

    def __init__(self, handler=None) -> None:
        self.requests: list[httpx.Request] = []
        self._handler = handler or self._ok

    @staticmethod
    def _ok(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"model": "gemma4:e2b", "message": {"role": "assistant", "content": "## Plan\n1. Do it"},
                  "prompt_eval_count": 35, "eval_count": 89, "done": True},
        )

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self._handler(request)

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self)


def make_client(tmp_path, ollama: FakeOllama | None = None) -> TestClient:
    return TestClient(create_app(str(tmp_path / "mock.db"), ollama_transport=(ollama or FakeOllama()).transport))


def test_pass_mode_forwards_to_ollamas_native_chat_with_thinking_off(tmp_path):
    ollama = FakeOllama()
    client = make_client(tmp_path, ollama)

    response = client.post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 200
    sent = ollama.requests[0]
    assert sent.url.path == "/api/chat"
    body = json.loads(sent.content)
    assert body["think"] is False
    assert body["stream"] is False
    assert body["model"] == "gemma4:e2b"
    assert body["options"] == {"num_predict": 300}
    # The Messages API carries the system prompt apart, and Ollama wants it as the first message.
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert body["messages"][0]["content"] == "You plan."


def test_pass_mode_returns_the_anthropic_messages_shape(tmp_path):
    body = make_client(tmp_path).post(CHAT, json=PLAN_REQUEST).json()

    assert body["type"] == "message" and body["role"] == "assistant"
    assert body["content"] == [{"type": "text", "text": "## Plan\n1. Do it"}]
    assert body["usage"] == {"input_tokens": 35, "output_tokens": 89}
    assert body["model"] == "gemma4:e2b"
    assert body["stop_reason"] == "end_turn"


def test_the_ollama_host_and_model_come_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://ollama.test:1234/")
    monkeypatch.setenv("OLLAMA_MODEL", "tiny:1b")
    ollama = FakeOllama()
    client = make_client(tmp_path, ollama)

    client.post(CHAT, json=PLAN_REQUEST)

    assert str(ollama.requests[0].url) == "http://ollama.test:1234/api/chat"
    assert json.loads(ollama.requests[0].content)["model"] == "tiny:1b"


def test_fail_mode_answers_500_without_calling_ollama(tmp_path):
    ollama = FakeOllama()
    client = make_client(tmp_path, ollama)
    client.post("/_admin/llm-mode", json={"mode": "fail"})

    response = client.post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 500
    assert response.json() == {"type": "error", "error": {"type": "api_error", "message": "injected failure"}}
    assert ollama.requests == []


def test_the_mode_toggles_at_runtime(tmp_path):
    client = make_client(tmp_path)
    assert client.get("/_admin/llm-mode").json()["mode"] == "pass"

    assert client.post("/_admin/llm-mode", json={"mode": "fixed"}).json() == {"mode": "fixed"}
    assert client.get("/_admin/llm-mode").json()["mode"] == "fixed"
    client.post("/_admin/llm-mode", json={"mode": "pass"})

    assert client.post(CHAT, json=PLAN_REQUEST).status_code == 200


def test_an_unknown_mode_is_a_400_and_changes_nothing(tmp_path):
    client = make_client(tmp_path)

    response = client.post("/_admin/llm-mode", json={"mode": "sometimes"})

    assert response.status_code == 400
    assert client.get("/_admin/llm-mode").json()["mode"] == "pass"


def test_the_initial_mode_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MOCK_LLM_MODE", "fixed")

    assert make_client(tmp_path).get("/_admin/llm-mode").json()["mode"] == "fixed"


def test_fixed_mode_never_calls_ollama_and_is_deterministic(tmp_path):
    ollama = FakeOllama()
    client = make_client(tmp_path, ollama)
    client.post("/_admin/llm-mode", json={"mode": "fixed"})

    first = client.post(CHAT, json=PLAN_REQUEST).json()
    second = client.post(CHAT, json=PLAN_REQUEST).json()

    assert (first["content"], first["usage"]) == (second["content"], second["usage"])
    assert ollama.requests == []
    assert "## Plan" in first["content"][0]["text"]
    assert first["usage"]["input_tokens"] > 0 and first["usage"]["output_tokens"] > 0


def test_fixed_plan_quotes_the_feedback_so_a_second_plan_differs(tmp_path):
    client = make_client(tmp_path)
    client.post("/_admin/llm-mode", json={"mode": "fixed"})
    reworked = {
        **PLAN_REQUEST,
        "messages": [{"role": "user", "content": "Ticket HOOK-102\n\nReviewer feedback: too vague\n\nReply with a plan."}],
    }

    first = client.post(CHAT, json=PLAN_REQUEST).json()["content"][0]["text"]
    second = client.post(CHAT, json=reworked).json()["content"][0]["text"]

    assert first != second
    assert "too vague" in second
    assert "too vague" not in first


def test_fixed_implement_returns_a_summary_and_a_diff_that_change_with_feedback(tmp_path):
    client = make_client(tmp_path)
    client.post("/_admin/llm-mode", json={"mode": "fixed"})
    ask = "Reply with a Summary line, then a unified diff."
    request = {"messages": [{"role": "user", "content": f"Implement.\n\n{ask}"}], "max_tokens": 100}
    reworked = {"messages": [{"role": "user", "content": f"Implement.\n\nReviewer feedback: missing tests\n\n{ask}"}],
                "max_tokens": 100}

    first = client.post(CHAT, json=request).json()["content"][0]["text"]
    second = client.post(CHAT, json=reworked).json()["content"][0]["text"]

    assert first.startswith("Summary:")
    assert "```diff" in first and "+++ b/src/app.py" in first
    assert first != second
    assert "missing tests" in second


def test_ollama_timeout_is_a_504(tmp_path):
    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    response = make_client(tmp_path, FakeOllama(slow)).post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 504


def test_ollama_down_is_a_502_naming_the_host(tmp_path):
    def down(request):
        raise httpx.ConnectError("refused", request=request)

    response = make_client(tmp_path, FakeOllama(down)).post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 502
    assert "cannot reach ollama" in response.json()["error"]["message"]


@pytest.mark.parametrize(
    "ollama_response",
    [
        httpx.Response(404, json={"error": "model not found"}),
        httpx.Response(200, json={"model": "m", "message": {"content": "  "}, "eval_count": 5}),
    ],
)
def test_an_ollama_error_or_empty_reply_is_a_502(tmp_path, ollama_response):
    response = make_client(tmp_path, FakeOllama(lambda request: ollama_response)).post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 502
