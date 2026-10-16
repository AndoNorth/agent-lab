from typing import Any

from n8n_integration.errors import IntegrationError


class FakeIntegrationClient:
    """Stands in for IntegrationClient in tests: canned results by webhook name, or one error.

    A result may be a callable that takes the request payload, so a test can vary its answer per call.
    """

    def __init__(self, results: dict[str, Any] | None = None, error: IntegrationError | None = None) -> None:
        self.results = results or {}
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    async def call(self, name: str, payload: dict, timeout_s: float | None = None) -> Any:
        self.calls.append((name, payload))
        if self.error is not None:
            raise self.error
        result = self.results[name]
        return result(payload) if callable(result) else result


class FakeRunner:
    """Stands in for the agent runner in tests. `results` maps a job id to the result it ends with."""

    def __init__(self, result=None, polls_before_done: int = 0) -> None:
        self.result = result
        self.polls_before_done = polls_before_done
        self.started: list[dict] = []
        self.cancelled: list[str] = []
        self._polls: dict[str, int] = {}
        self.error: IntegrationError | None = None
        self.refusal: str | None = None
        self.traces: dict[str, list[dict]] = {}

    async def ready(self) -> str | None:
        return self.refusal

    async def trace(self, job_id: str) -> list[dict]:
        if self.error is not None:
            raise self.error
        return self.traces.get(job_id, [])

    async def start(self, job: dict) -> dict:
        if self.error is not None:
            raise self.error
        self.started.append(job)
        return {"job_id": job["job_id"], "state": "queued"}

    async def get(self, job_id: str) -> dict:
        self._polls[job_id] = self._polls.get(job_id, 0) + 1
        if self._polls[job_id] <= self.polls_before_done:
            return {"state": "running", "progress": {"turns": 1, "tokens_so_far": 0, "last_tool": "read_file"}}
        job = next(j for j in self.started if j["job_id"] == job_id)
        result = self.result(job) if callable(self.result) else self.result
        return {"state": "done", "result": result}

    async def cancel(self, job_id: str) -> None:
        self.cancelled.append(job_id)
