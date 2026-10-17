"""The subscription guard: the product agent never runs on the user's Claude subscription.

A Claude subscription token, or a real Anthropic key sitting next to a local model, is almost always a
mistake that would quietly bill the wrong account, so the runner refuses to start a job while one is in
the environment it (and so its harness) can see.
"""

import re
from collections.abc import Mapping

from providers.model import ModelConfigError, resolve_model

_OAUTH_VALUE = re.compile(r"sk-ant-oat")
_REAL_KEY = re.compile(r"sk-ant-")


def refusal(environ: Mapping[str, str], model_implement: str) -> str | None:
    """Why a harness may not start in this environment, or None when it may.

    An OAuth token is refused whatever the model is. A real API key is refused unless the implement model is
    an `anthropic/` one, which is the deliberate Haiku switch and the one place a key is meant to be.
    """
    if environ.get("CLAUDE_CODE_OAUTH_TOKEN"):
        return (
            "CLAUDE_CODE_OAUTH_TOKEN is set. The ticket agent never runs on a Claude subscription: "
            "remove it and use a local model, or an Anthropic API key with AIATM_MODEL_IMPLEMENT=anthropic/<model>."
        )
    for name, value in environ.items():
        if _OAUTH_VALUE.search(value or ""):
            return f"{name} holds a Claude subscription (OAuth) token. The ticket agent never runs on a Claude subscription: remove it."
    try:
        anthropic_model = resolve_model(model_implement, {}).provider == "anthropic"
    except ModelConfigError:
        anthropic_model = False
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        if _REAL_KEY.match(environ.get(name, "")) and not (
            anthropic_model and name == "ANTHROPIC_API_KEY"
        ):
            return (
                f"{name} holds a real Anthropic key, but AIATM_MODEL_IMPLEMENT={model_implement} is not an anthropic/ model. "
                f"Remove the key, or set AIATM_MODEL_IMPLEMENT=anthropic/<model> to use it on purpose."
            )
    return None
