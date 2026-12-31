import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Settings:
    temporal_address: str
    task_queue: str
    n8n_base_url: str
    tracker_base_url: str
    codehost_base_url: str
    runner_url: str
    wrapper_url: str
    integration_key: str
    # Opens only the redeem and status routes of a token handle, so the runner needs no more than that. Empty means not set.
    redeem_key: str
    harness: str
    model_plan: str
    model_implement: str
    llm_plan_timeout_s: float
    harness_timeout_s: float
    inference_url: str
    rate_cap_per_hour: int
    min_llm_tokens: int
    # The AI workspace's pipelines directory. Empty means every run uses the built-in flow.
    pipelines_dir: str = ""
    # The AI workspace directory holding `domains.yaml` and `locks.yaml`. Empty turns the spec checks off.
    registry_dir: str = ""
    # CI watch after the merge request opens: seconds between polls, the longest wait (0 turns the step off), fix attempts.
    ci_poll_s: int = 30
    ci_wait_s: int = 0
    ci_fix_attempts: int = 2
    # How old the operator's mirror sync may be before a run that pins a commit refuses to start, in hours.
    mirror_max_age_h: float = 24.0
    # Writes the engine's artifacts on the runner. Empty means the pinned commit is not recorded in run.json.
    artifact_key: str = ""
    # The wrapper's metrics database, on its data volume. Empty keeps it in memory, so it is lost on a restart.
    metrics_db_path: str = ""
    # Days the metrics index keeps rows before the daily prune deletes them.
    metrics_retention_days: int = 30

    @classmethod
    def from_env(cls) -> "Settings":
        n8n = os.environ.get("SFCT_N8N_BASE_URL", "http://n8n:5678")
        default_ports = f"{n8n.rstrip('/')}/webhook/int"
        return cls(
            temporal_address=os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
            task_queue=os.environ.get("SFCT_TASK_QUEUE", "ticket-to-mr"),
            n8n_base_url=n8n,
            # Both ports default to n8n's webhooks, and point at local-backend for the file and local backends.
            tracker_base_url=os.environ.get("SFCT_TRACKER_BASE_URL") or default_ports,
            codehost_base_url=os.environ.get("SFCT_CODEHOST_BASE_URL") or default_ports,
            runner_url=os.environ.get("SFCT_RUNNER_URL", "http://agent-runner:8200"),
            wrapper_url=os.environ.get("SFCT_WRAPPER_URL", "http://wrapper:8100"),
            integration_key=os.environ.get("SFCT_INTEGRATION_KEY", ""),
            redeem_key=os.environ.get("SFCT_REDEEM_KEY", ""),
            harness=os.environ.get("SFCT_HARNESS", "fake"),
            model_plan=os.environ.get("SFCT_MODEL_PLAN", "mock/fixed"),
            model_implement=os.environ.get("SFCT_MODEL_IMPLEMENT", "mock/fixed"),
            llm_plan_timeout_s=float(os.environ.get("SFCT_LLM_PLAN_TIMEOUT_S", "300")),
            harness_timeout_s=float(os.environ.get("SFCT_HARNESS_TIMEOUT_S", "900")),
            inference_url=os.environ.get("SFCT_INFERENCE_URL", "http://inference-gateway:8400"),
            rate_cap_per_hour=int(os.environ.get("SFCT_RATE_CAP_PER_HOUR", "5")),
            min_llm_tokens=int(os.environ.get("SFCT_MIN_LLM_TOKENS", "500")),
            pipelines_dir=os.environ.get("SFCT_PIPELINES_DIR", ""),
            registry_dir=os.environ.get("SFCT_REGISTRY_DIR", ""),
            ci_poll_s=int(os.environ.get("SFCT_CI_POLL_S", "30")),
            ci_wait_s=int(os.environ.get("SFCT_CI_WAIT_S", "0")),
            ci_fix_attempts=int(os.environ.get("SFCT_CI_FIX_ATTEMPTS", "2")),
            mirror_max_age_h=float(os.environ.get("SFCT_MIRROR_MAX_AGE_H", "24")),
            artifact_key=os.environ.get("SFCT_ARTIFACT_KEY", ""),
            metrics_db_path=os.environ.get("SFCT_METRICS_DB_PATH", ""),
            metrics_retention_days=int(os.environ.get("SFCT_METRICS_RETENTION_DAYS", "30")),
        )

    @property
    def metrics_snapshot_dir(self) -> str:
        """The fixed folder of monthly snapshots, beside the metrics database on the data volume. Empty without a
        database file, since a snapshot kept only in memory would not outlive the month."""
        return str(Path(self.metrics_db_path).parent / "snapshots") if self.metrics_db_path else ""

    @property
    def llm_base_url(self) -> str:
        """The plan call always goes through n8n's `int-llm-plan`, whichever backend serves the ports."""
        return f"{self.n8n_base_url.rstrip('/')}/webhook/int"
