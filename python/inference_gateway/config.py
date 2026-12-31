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
    # Days a ledger row is kept before the daily delete removes it.
    metrics_retention_days: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            db_path=os.environ.get("SFCT_GATEWAY_DB_PATH", "/data/gateway.db"),
            integration_key=os.environ.get("SFCT_INTEGRATION_KEY", ""),
            tpm_limit=int(os.environ.get("SFCT_INFERENCE_TPM_LIMIT", "600000")),
            max_concurrent=int(os.environ.get("SFCT_INFERENCE_MAX_CONCURRENT", "1")),
            queue_wait_s=float(os.environ.get("SFCT_INFERENCE_QUEUE_WAIT_S", "120")),
            upstream_timeout_s=float(os.environ.get("SFCT_INFERENCE_UPSTREAM_TIMEOUT_S", "300")),
            models={
                name: os.environ[name]
                for name in ("SFCT_MODEL_PLAN", "SFCT_MODEL_IMPLEMENT")
                if os.environ.get(name)
            },
            metrics_retention_days=int(os.environ.get("SFCT_METRICS_RETENTION_DAYS", "30")),
        )
