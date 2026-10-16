import os
from collections.abc import Mapping
from pathlib import Path

from providers.model import ResolvedModel


def harness_env(model: ResolvedModel, workspace: Path, environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The whole environment a harness process gets: no git token, no integration key, no subscription token.

    A local model is reached with a placeholder key, because the inference gateway (or an unauthenticated Ollama)
    is the only thing the harness talks to, and the real key lives there. The one real key a harness may hold is
    the Anthropic API key of an `anthropic/` model, which is the deliberate Haiku switch until the gateway holds it.
    """
    environ = os.environ if environ is None else environ
    key = environ.get(model.key_var, "") if model.key_var else ""
    return {
        "PATH": environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(workspace),
        "LANG": "C.UTF-8",
        "ANTHROPIC_BASE_URL": model.base_url,
        "ANTHROPIC_API_KEY": key or "placeholder",
    }
