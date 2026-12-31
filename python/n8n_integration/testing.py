from typing import Any

from n8n_integration.errors import IntegrationError


class FakeIntegrationClient:
    """Stands in for IntegrationClient in tests: canned results by webhook name, or one error.

    A result may be a callable that takes the request payload, so a test can vary its answer per call.
    """

    def __init__(
        self, results: dict[str, Any] | None = None, error: IntegrationError | None = None
    ) -> None:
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
        self.stored: dict[str, dict[str, dict]] = {}
        self.pins: dict[str, dict] = {}
        self.prepared: list[tuple[str, str, float]] = []
        # Every artifact write in order, since `stored` keeps only the latest of a name.
        self.puts: list[dict] = []

    async def prepare(self, run_id: str, target: str, max_age_h: float) -> dict:
        if self.error is not None:
            raise self.error
        self.prepared.append((run_id, target, max_age_h))
        return self.pins.get(target, {"base_sha": "0123456789abcdef"})

    async def put_artifact(
        self, run_id: str, name: str, content: str, step: str, key: str, job_id: str = ""
    ) -> dict:
        version = {"name": name, "version": 1, "content": content, "step": step, "key": key}
        self.stored.setdefault(run_id, {})[name] = version
        self.puts.append({"run_id": run_id, **version})
        return version

    async def runs(self) -> list[str]:
        if self.error is not None:
            raise self.error
        return sorted(self.stored)

    async def artifacts(self, run_id: str) -> list[dict]:
        if self.error is not None:
            raise self.error
        return [
            {"name": n, "current": a["version"]} for n, a in self.stored.get(run_id, {}).items()
        ]

    async def artifact(self, run_id: str, name: str, version: int | None = None) -> dict | None:
        if self.error is not None:
            raise self.error
        return self.stored.get(run_id, {}).get(name)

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
            return {
                "state": "running",
                "progress": {"turns": 1, "tokens_so_far": 0, "last_tool": "read_file"},
            }
        job = next(j for j in self.started if j["job_id"] == job_id)
        result = self.result(job) if callable(self.result) else self.result
        return {"state": "done", "result": result}

    async def cancel(self, job_id: str) -> None:
        self.cancelled.append(job_id)


class FakeGateway:
    """Stands in for the inference gateway in tests: it keeps allowances and per-job usage like the real one.

    A test sets `blocked_until` to put the shared limit in force, and `spend(job_id, ...)` to give a job a ledger.
    """

    def __init__(self) -> None:
        self.blocked_until: str | None = None
        self.allowances: dict[str, int] = {}
        self.usages: dict[str, dict] = {}
        self.error: IntegrationError | None = None
        self.calls: list[tuple[str, tuple]] = []

    def spend(
        self, job_id: str, input_tokens: int, output_tokens: int, estimated: bool = False
    ) -> None:
        self.usages[job_id] = {
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "requests": 1,
            "estimated": estimated,
        }

    async def status(self) -> dict:
        self.calls.append(("status", ()))
        if self.error is not None:
            raise self.error
        return {
            "window_tokens": 0,
            "tpm_limit": 600_000,
            "in_flight": 0,
            "queued": 0,
            "blocked_until": self.blocked_until,
        }

    async def set_allowance(self, run_id: str, job_id: str, tokens: int) -> dict:
        self.calls.append(("set_allowance", (run_id, job_id, tokens)))
        if self.error is not None:
            raise self.error
        self.allowances.setdefault(job_id, tokens)
        return {"run_id": run_id, "job_id": job_id, "tokens": self.allowances[job_id], "used": 0}

    async def usage(self, run_id: str, job_id: str | None = None) -> dict:
        self.calls.append(("usage", (run_id, job_id)))
        if self.error is not None:
            raise self.error
        return self.usages.get(
            job_id or "", {"input_tokens": 0, "output_tokens": 0, "requests": 0, "estimated": False}
        )
