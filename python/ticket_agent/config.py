import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    temporal_address: str
    task_queue: str
    n8n_base_url: str
    tracker_base_url: str
    codehost_base_url: str
    runner_url: str
    integration_key: str
    harness: str
    model_plan: str
    model_implement: str
    llm_plan_timeout_s: float
    harness_timeout_s: float
    inference_url: str
    rate_cap_per_hour: int
    min_llm_tokens: int

    @classmethod
    def from_env(cls) -> "Settings":
        n8n = os.environ.get("N8N_BASE_URL", "http://n8n:5678")
        default_ports = f"{n8n.rstrip('/')}/webhook/int"
        return cls(
            temporal_address=os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
            task_queue=os.environ.get("TASK_QUEUE", "ticket-to-mr"),
            n8n_base_url=n8n,
            # Both ports default to n8n's webhooks, and point at local-backend for the file and local backends.
            tracker_base_url=os.environ.get("TRACKER_BASE_URL") or default_ports,
            codehost_base_url=os.environ.get("CODEHOST_BASE_URL") or default_ports,
            runner_url=os.environ.get("RUNNER_URL", "http://agent-runner:8200"),
            integration_key=os.environ.get("INTEGRATION_KEY", ""),
            harness=os.environ.get("HARNESS", "fake"),
            model_plan=os.environ.get("MODEL_PLAN", "mock/fixed"),
            model_implement=os.environ.get("MODEL_IMPLEMENT", "mock/fixed"),
            llm_plan_timeout_s=float(os.environ.get("LLM_PLAN_TIMEOUT_S", "300")),
            harness_timeout_s=float(os.environ.get("HARNESS_TIMEOUT_S", "900")),
            inference_url=os.environ.get("INFERENCE_URL", "http://inference-gateway:8400"),
            rate_cap_per_hour=int(os.environ.get("RATE_CAP_PER_HOUR", "5")),
            min_llm_tokens=int(os.environ.get("MIN_LLM_TOKENS", "500")),
        )

    @property
    def llm_base_url(self) -> str:
        """The plan call always goes through n8n's `int-llm-plan`, whichever backend serves the ports."""
        return f"{self.n8n_base_url.rstrip('/')}/webhook/int"
