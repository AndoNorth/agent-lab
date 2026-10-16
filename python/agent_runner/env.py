import os
from collections.abc import Mapping
from pathlib import Path

from providers.model import ResolvedModel


def harness_home(workspace: Path) -> Path:
    """Where a harness keeps its own config and caches: beside the workspace, never in it, so none of it is published."""
    return workspace.parent / "harness-home"


def harness_env(
    model: ResolvedModel,
    workspace: Path,
    environ: Mapping[str, str] | None = None,
    *,
    inference_url: str = "",
    run_id: str = "",
    job_id: str = "",
) -> dict[str, str]:
    """The whole environment a harness process gets: no git token, no integration key, no subscription token.

    A local model is reached with a placeholder key, because the inference gateway (or an unauthenticated Ollama)
    is the only thing the harness talks to, and the real key lives there. The one real key a harness may hold is
    the Anthropic API key of an `anthropic/` model, when no gateway is configured.

    With `inference_url` the harness talks to the gateway only, under `/run/<run_id>` so the gateway knows the run,
    and names its job in a header. The key is then always the placeholder, whatever the provider.
    """
    environ = os.environ if environ is None else environ
    if inference_url:
        return {
            "PATH": environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(harness_home(workspace)),
            "LANG": "C.UTF-8",
            "ANTHROPIC_BASE_URL": f"{inference_url.rstrip('/')}/run/{run_id}",
            "ANTHROPIC_API_KEY": "placeholder",
            "ANTHROPIC_CUSTOM_HEADERS": f"X-Job-Id: {job_id}",
        }
    key = environ.get(model.key_var, "") if model.key_var else ""
    return {
        "PATH": environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(harness_home(workspace)),
        "LANG": "C.UTF-8",
        "ANTHROPIC_BASE_URL": model.base_url,
        "ANTHROPIC_API_KEY": key or "placeholder",
    }
