from typing import Any, Protocol

import httpx

from n8n_integration.errors import IntegrationError, is_retryable_status


class JobRunner(Protocol):
    async def start(self, job: dict) -> dict: ...
    async def get(self, job_id: str) -> dict: ...
    async def cancel(self, job_id: str) -> None: ...
    async def ready(self) -> str | None: ...
    async def trace(self, job_id: str) -> list[dict]: ...
    async def prepare(self, run_id: str, target: str, max_age_h: float) -> dict: ...
    async def runs(self) -> list[str]: ...
    async def artifacts(self, run_id: str) -> list[dict]: ...
    async def artifact(self, run_id: str, name: str, version: int | None = None) -> dict | None: ...
    async def put_artifact(
        self, run_id: str, name: str, content: str, step: str, key: str, job_id: str = ""
    ) -> dict: ...


class RunnerClient:
    """Talks to the agent runner (`POST /jobs`, `GET /jobs/{id}`, `DELETE /jobs/{id}`)."""

    def __init__(
        self,
        base_url: str,
        timeout_s: float = 20.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), timeout=timeout_s, transport=transport
        )

    async def _send(self, method: str, path: str, **kwargs: Any) -> httpx.Response:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as err:
            raise IntegrationError(504, "the agent runner timed out", True) from err
        except httpx.TransportError as err:
            raise IntegrationError(503, f"cannot reach the agent runner: {err}", True) from err
        return response

    @staticmethod
    def _fail(response: httpx.Response) -> IntegrationError:
        text = response.text[:200] or response.reason_phrase
        try:
            # The runner explains a refusal in its own words, and that sentence is what a person needs to read.
            text = response.json()["message"] or text
        except (ValueError, KeyError, TypeError):
            pass
        # A job unknown to the runner after a restart is an infrastructure fault, so it is retried.
        retryable = response.status_code == 404 or is_retryable_status(response.status_code)
        return IntegrationError(
            response.status_code, f"agent runner answered {response.status_code}: {text}", retryable
        )

    async def start(self, job: dict) -> dict:
        response = await self._send("POST", "/jobs", json=job)
        if not response.is_success:
            raise self._fail(response)
        return response.json()

    async def get(self, job_id: str) -> dict:
        response = await self._send("GET", f"/jobs/{job_id}")
        if not response.is_success:
            raise self._fail(response)
        return response.json()

    async def cancel(self, job_id: str) -> None:
        await self._send("DELETE", f"/jobs/{job_id}")

    async def ready(self) -> str | None:
        """Why the runner will not start a job (its subscription guard), or None. An unreachable runner is not a refusal."""
        try:
            response = await self._send("GET", "/healthz")
        except IntegrationError:
            return None
        if response.status_code == 503:
            try:
                return response.json().get("message")
            except ValueError:
                return "the agent runner refused to start"
        return None

    async def trace(self, job_id: str) -> list[dict]:
        response = await self._send("GET", f"/jobs/{job_id}/trace")
        if response.status_code == 404:
            return []
        if not response.is_success:
            raise self._fail(response)
        return response.json()["entries"]

    async def prepare(self, run_id: str, target: str, max_age_h: float) -> dict:
        """The commit to pin for a target. A stale or missing mirror is a 409 that carries what the operator should do."""
        response = await self._send(
            "POST", "/prepare", json={"run_id": run_id, "target": target, "max_age_h": max_age_h}
        )
        if not response.is_success:
            raise self._fail(response)
        return response.json()

    async def runs(self) -> list[str]:
        """The ids of the runs the artifact store holds anything for."""
        response = await self._send("GET", "/artifacts")
        if not response.is_success:
            raise self._fail(response)
        return response.json()["runs"]

    async def artifacts(self, run_id: str) -> list[dict]:
        response = await self._send("GET", f"/artifacts/{run_id}")
        if not response.is_success:
            raise self._fail(response)
        return response.json()["artifacts"]

    async def artifact(self, run_id: str, name: str, version: int | None = None) -> dict | None:
        """One artifact version with its content, or None when the run has no such artifact."""
        params = {"version": version} if version else None
        response = await self._send("GET", f"/artifacts/{run_id}/{name}", params=params)
        if response.status_code == 404:
            return None
        if not response.is_success:
            raise self._fail(response)
        return response.json()

    async def put_artifact(
        self, run_id: str, name: str, content: str, step: str, key: str, job_id: str = ""
    ) -> dict:
        """The engine's write, with the runner's artifact key. A refusal's reason reaches the caller."""
        response = await self._send(
            "PUT",
            f"/artifacts/{run_id}/{name}",
            json={"content": content, "step": step, "job_id": job_id},
            headers={"X-Artifact-Key": key},
        )
        if not response.is_success:
            raise self._fail(response)
        return response.json()

    async def aclose(self) -> None:
        await self._http.aclose()
