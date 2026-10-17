import pytest

from providers.model import ModelConfigError, require_model_keys, resolve_model


def test_ollama_is_keyless_and_uses_the_host_setting():
    resolved = resolve_model("ollama/gemma4:e2b", {"AIATM_OLLAMA_HOST": "http://box:11434/"})

    assert (resolved.provider, resolved.model, resolved.base_url, resolved.key_var) == (
        "ollama",
        "gemma4:e2b",
        "http://box:11434",
        None,
    )


def test_ollama_defaults_to_the_compose_service():
    assert resolve_model("ollama/gemma4:e2b", {}).base_url == "http://ollama:11434"


def test_a_model_id_with_slashes_keeps_them():
    assert resolve_model("ollama/hf.co/org/name:Q4_K_M", {}).model == "hf.co/org/name:Q4_K_M"


def test_anthropic_needs_a_key_variable():
    resolved = resolve_model("anthropic/claude-haiku-5-5", {})

    assert resolved.key_var == "ANTHROPIC_API_KEY"
    assert resolved.base_url == "https://api.anthropic.com"


def test_mock_uses_the_mock_llm_url():
    assert (
        resolve_model("mock/fixed", {"AIATM_MOCK_LLM_URL": "http://m:1/llm"}).base_url
        == "http://m:1/llm"
    )


@pytest.mark.parametrize("spec", ["", "gemma4", "ollama/", "ollama/  ", "openai/gpt-4", "/model"])
def test_a_bad_spec_is_rejected(spec):
    with pytest.raises(ModelConfigError):
        resolve_model(spec, {})


def test_an_anthropic_model_with_no_key_stops_startup_naming_the_variable():
    with pytest.raises(
        ModelConfigError,
        match="AIATM_MODEL_IMPLEMENT=anthropic/claude-haiku-5-5 needs ANTHROPIC_API_KEY",
    ):
        require_model_keys(
            {
                "AIATM_MODEL_PLAN": "ollama/gemma4:e2b",
                "AIATM_MODEL_IMPLEMENT": "anthropic/claude-haiku-5-5",
            },
            {},
        )


def test_keyless_models_and_a_set_key_pass():
    require_model_keys(
        {"AIATM_MODEL_PLAN": "ollama/gemma4:e2b", "AIATM_MODEL_IMPLEMENT": "mock/fixed"}, {}
    )
    require_model_keys(
        {"AIATM_MODEL_IMPLEMENT": "anthropic/claude-haiku-5-5"}, {"ANTHROPIC_API_KEY": "k"}
    )


def test_an_unknown_provider_names_the_setting():
    with pytest.raises(ModelConfigError, match="AIATM_MODEL_PLAN"):
        require_model_keys({"AIATM_MODEL_PLAN": "openai/gpt-4"}, {})
