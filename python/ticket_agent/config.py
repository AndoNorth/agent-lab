import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    temporal_address: str
    task_queue: str
    n8n_base_url: str
    integration_key: str
    stub_delay_s: float

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            temporal_address=os.environ.get("TEMPORAL_ADDRESS", "localhost:7233"),
            task_queue=os.environ.get("TASK_QUEUE", "ticket-to-mr"),
            n8n_base_url=os.environ.get("N8N_BASE_URL", "http://n8n:5678"),
            integration_key=os.environ.get("INTEGRATION_KEY", ""),
            stub_delay_s=float(os.environ.get("STUB_DELAY_S", "1.0")),
        )
