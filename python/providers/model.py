import os
from collections.abc import Mapping
from dataclasses import dataclass


class ModelConfigError(ValueError):
    """A model setting that cannot be used. The message names the setting or variable to fix."""


@dataclass(frozen=True)
class ResolvedModel:
    provider: str
    model: str  # the bare id the upstream knows
    base_url: str
    key_var: str | None  # the env var that must hold the key, None for a keyless provider


# provider -> (upstream URL variable, its default, key variable)
_PROVIDERS: dict[str, tuple[str | None, str, str | None]] = {
    "ollama": ("AIATM_OLLAMA_HOST", "http://ollama:11434", None),
    "anthropic": ("AIATM_ANTHROPIC_API_URL", "https://api.anthropic.com", "ANTHROPIC_API_KEY"),
    "mock": ("AIATM_MOCK_LLM_URL", "http://mock-apis:8000/llm", None),
}


def resolve_model(spec: str, env: Mapping[str, str] | None = None) -> ResolvedModel:
    """Parses a `provider/model` string. The runner and the gateway share this one rule.

    The model id may itself contain slashes and colons (`ollama/hf.co/org/name:Q4`), so only the
    first slash splits the provider off.
    """
    env = os.environ if env is None else env
    provider, sep, model = spec.partition("/")
    if not sep or not model.strip():
        raise ModelConfigError(
            f"model {spec!r} must look like provider/model, for example ollama/gemma4:e2b"
        )
    if provider not in _PROVIDERS:
        raise ModelConfigError(
            f"model {spec!r} has an unknown provider {provider!r}, use one of {', '.join(_PROVIDERS)}"
        )
    url_var, default_url, key_var = _PROVIDERS[provider]
    base_url = (env.get(url_var) if url_var else None) or default_url
    return ResolvedModel(provider, model.strip(), base_url.rstrip("/"), key_var)


def require_model_keys(specs: Mapping[str, str], env: Mapping[str, str] | None = None) -> None:
    """Stops startup with the variable named when a model's provider needs a key that is not set.

    `specs` maps the setting name (`AIATM_MODEL_IMPLEMENT`) to its value, so the message names both.
    """
    env = os.environ if env is None else env
    for setting, spec in specs.items():
        try:
            resolved = resolve_model(spec, env)
        except ModelConfigError as err:
            raise ModelConfigError(f"{setting}: {err}") from err
        if resolved.key_var and not env.get(resolved.key_var):
            raise ModelConfigError(f"{setting}={spec} needs {resolved.key_var}, which is not set")
