import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    db_path: str
    integration_key: str
    # Tokens per minute over every run, and how many model calls run at once. A local GPU serves one at a time.
    tpm_limit: int
    max_concurrent: int
    # How long a call may queue for a slot before it gets 429.
    queue_wait_s: float
    # How long the upstream may send no bytes before the call is cut.
    upstream_timeout_s: float
    # The model settings the stack runs with, so a provider that needs a key it lacks stops the start-up.
    models: dict[str, str]

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=os.environ.get("AIATM_GATEWAY_DB_PATH", "/data/gateway.db"),
            integration_key=os.environ.get("AIATM_INTEGRATION_KEY", ""),
            tpm_limit=int(os.environ.get("AIATM_INFERENCE_TPM_LIMIT", "600000")),
            max_concurrent=int(os.environ.get("AIATM_INFERENCE_MAX_CONCURRENT", "1")),
            queue_wait_s=float(os.environ.get("AIATM_INFERENCE_QUEUE_WAIT_S", "120")),
            upstream_timeout_s=float(os.environ.get("AIATM_INFERENCE_UPSTREAM_TIMEOUT_S", "300")),
            models={
                name: os.environ[name]
                for name in ("AIATM_MODEL_PLAN", "AIATM_MODEL_IMPLEMENT")
                if os.environ.get(name)
            },
        )
