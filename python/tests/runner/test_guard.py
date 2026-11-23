import pytest

from agent_runner.guard import refusal


def test_a_clean_environment_is_allowed_for_a_local_model():
    assert (
        refusal({"PATH": "/usr/bin", "ANTHROPIC_API_KEY": "placeholder"}, "ollama/gemma4:latest")
        is None
    )
    assert refusal({"ANTHROPIC_API_KEY": "mock-key-not-a-secret"}, "mock/fixed") is None


@pytest.mark.parametrize(
    "model", ["ollama/gemma4:latest", "anthropic/claude-haiku-5-5", "mock/fixed"]
)
def test_an_oauth_token_is_refused_whatever_the_model(model):
    why = refusal({"CLAUDE_CODE_OAUTH_TOKEN": "anything"}, model)

    assert why and "CLAUDE_CODE_OAUTH_TOKEN" in why and "subscription" in why


def test_an_oauth_token_hiding_under_another_name_is_refused():
    why = refusal({"SOME_VAR": "sk-ant-oat01-abcdef"}, "anthropic/claude-haiku-5-5")

    assert why and "SOME_VAR" in why


@pytest.mark.parametrize("name", ["ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"])
def test_a_real_key_beside_a_local_model_is_refused(name):
    why = refusal({name: "sk-ant-api03-realrealreal"}, "ollama/gemma4:latest")

    assert why and name in why and "AIATM_MODEL_IMPLEMENT=ollama/gemma4:latest" in why
    assert "realrealreal" not in why


def test_the_api_key_of_an_anthropic_model_is_the_deliberate_haiku_switch():
    assert (
        refusal({"ANTHROPIC_API_KEY": "sk-ant-api03-realrealreal"}, "anthropic/claude-haiku-5-5")
        is None
    )


def test_an_auth_token_is_still_refused_with_an_anthropic_model():
    assert refusal(
        {"ANTHROPIC_AUTH_TOKEN": "sk-ant-api03-realrealreal"}, "anthropic/claude-haiku-5-5"
    )


def test_an_ambient_oauth_token_is_still_refused_when_a_run_token_exists():
    # A token redeemed for one job lives only in AdapterInput.run_token, never in the environment the guard reads.
    why = refusal({"CLAUDE_CODE_OAUTH_TOKEN": "sk-ant-oat01-ambient"}, "mock/fixed")

    assert why and "CLAUDE_CODE_OAUTH_TOKEN" in why
