import pytest
from fastapi.testclient import TestClient

from mock_apis.app import create_app

CHAT = "/llm/v1/messages"
PLAN_REQUEST = {
    "system": "You plan.",
    "messages": [{"role": "user", "content": "Ticket HOOK-102"}],
    "max_tokens": 300,
}


@pytest.fixture
def client(tmp_path):
    return TestClient(create_app(str(tmp_path / "mock.db")))


def test_the_default_mode_is_fixed_and_needs_no_model(client):
    assert client.get("/_admin/llm-mode").json() == {
        "mode": "fixed",
        "modes": ["fail", "fixed", "ask", "ask-always"],
    }

    response = client.post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 200


def test_the_reply_has_the_anthropic_messages_shape(client):
    body = client.post(CHAT, json={**PLAN_REQUEST, "model": "fixed"}).json()

    assert body["type"] == "message" and body["role"] == "assistant"
    assert body["model"] == "fixed"
    assert body["stop_reason"] == "end_turn"
    assert body["content"][0]["type"] == "text" and "## Plan" in body["content"][0]["text"]
    assert body["content"][0]["text"].rstrip().endswith("Confidence: 0.9")
    assert body["usage"]["input_tokens"] > 0 and body["usage"]["output_tokens"] > 0


def test_fixed_mode_is_deterministic(client):
    first = client.post(CHAT, json=PLAN_REQUEST).json()
    second = client.post(CHAT, json=PLAN_REQUEST).json()

    assert (first["content"], first["usage"]) == (second["content"], second["usage"])


def test_fixed_plan_quotes_the_feedback_so_a_second_plan_differs(client):
    reworked = {
        **PLAN_REQUEST,
        "messages": [
            {
                "role": "user",
                "content": "Ticket HOOK-102\n\nReviewer feedback: too vague\n\nReply with a plan.",
            }
        ],
    }

    first = client.post(CHAT, json=PLAN_REQUEST).json()["content"][0]["text"]
    second = client.post(CHAT, json=reworked).json()["content"][0]["text"]

    assert first != second
    assert "too vague" in second and "too vague" not in first


def test_fail_mode_answers_500_in_the_anthropic_error_shape(client):
    client.post("/_admin/llm-mode", json={"mode": "fail"})

    response = client.post(CHAT, json=PLAN_REQUEST)

    assert response.status_code == 500
    assert response.json() == {
        "type": "error",
        "error": {"type": "api_error", "message": "injected failure"},
    }


def test_the_mode_toggles_at_runtime(client):
    assert client.post("/_admin/llm-mode", json={"mode": "fail"}).json() == {"mode": "fail"}
    assert client.post(CHAT, json=PLAN_REQUEST).status_code == 500

    client.post("/_admin/llm-mode", json={"mode": "fixed"})

    assert client.post(CHAT, json=PLAN_REQUEST).status_code == 200


@pytest.mark.parametrize("mode", ["pass", "sometimes"])
def test_an_unknown_mode_is_a_400_and_changes_nothing(client, mode):
    response = client.post("/_admin/llm-mode", json={"mode": mode})

    assert response.status_code == 400
    assert client.get("/_admin/llm-mode").json()["mode"] == "fixed"


def test_the_initial_mode_comes_from_the_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("AIATM_MOCK_LLM_MODE", "fail")

    assert (
        TestClient(create_app(str(tmp_path / "mock.db"))).get("/_admin/llm-mode").json()["mode"]
        == "fail"
    )


def plan_request(content: str) -> dict:
    return {**PLAN_REQUEST, "messages": [{"role": "user", "content": content}]}


def text_of(client, content: str, scenario: str | None = None) -> str:
    headers = {"X-Sim-Scenario": scenario} if scenario else {}
    return client.post(CHAT, json=plan_request(content), headers=headers).json()["content"][0][
        "text"
    ]


ANSWERED = "Ticket BUG-404\n\nClarifying questions you asked, with the answers:\nQ: Which step?\nA: the payment\nQ: How often?\nA: Use your best judgement.\n\nReply."
NO_MORE = "Ticket BUG-404\n\nDo not ask any questions. State the assumptions you make in the plan."


def test_an_ambiguous_ticket_gets_questions_and_then_a_plan_that_reflects_the_answers(client):
    first = text_of(client, "Ticket BUG-404", "ambiguous")

    assert first.splitlines()[0] == "QUESTIONS"
    assert first.splitlines()[1].startswith("1. ")

    second = text_of(client, ANSWERED, "ambiguous")

    assert "## Plan" in second and "Confidence: 0.9" in second
    assert "the payment; Use your best judgement." in second


def test_another_scenario_and_a_missing_header_plan_at_once(client):
    for scenario in (None, "small", "large"):
        assert "## Plan" in text_of(client, "Ticket BUG-404", scenario)


def test_an_ambiguous_ticket_plans_with_assumptions_when_it_may_not_ask(client):
    text = text_of(client, NO_MORE, "ambiguous")

    assert "## Plan" in text and "Assumption:" in text


def test_ask_mode_asks_until_told_not_to(client):
    client.post("/_admin/llm-mode", json={"mode": "ask"})

    assert text_of(client, "Ticket HOOK-102").startswith("QUESTIONS")
    assert text_of(client, ANSWERED).startswith("QUESTIONS")
    assert "## Plan" in text_of(client, NO_MORE)


def test_ask_always_mode_ignores_the_instruction_not_to_ask(client):
    client.post("/_admin/llm-mode", json={"mode": "ask-always"})

    assert text_of(client, NO_MORE).startswith("QUESTIONS")
