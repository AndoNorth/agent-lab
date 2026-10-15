import os
from pathlib import Path


def harness_env(base_url: str, workspace: Path) -> dict[str, str]:
    """The whole environment a harness process gets: no git token, no integration key, no real API key.

    The model key is a placeholder, because the inference gateway (or an unauthenticated Ollama) is the
    only thing the harness reaches, and the real key lives there.
    """
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(workspace),
        "LANG": "C.UTF-8",
        "ANTHROPIC_BASE_URL": base_url,
        "ANTHROPIC_AUTH_TOKEN": "placeholder",
    }
