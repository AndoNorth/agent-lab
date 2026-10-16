from typing import Any, Protocol

import httpx

from n8n_integration.errors import IntegrationError, is_retryable_status


class GatewayCaller(Protocol):
    async def status(self) -> dict: ...
    async def set_allowance(self, run_id: str, job_id: str, tokens: int) -> dict: ...
    async def usage(self, run_id: str, job_id: str | None = None) -> dict: ...


class GatewayClient:
    """Talks to the admin side of the inference gateway: its status, a job's allowance and a job's token usage.

    The model route of the gateway needs no key and is never called from here.
    """

    def __init__(
        self,
        base_url: str,
        key: str,
        timeout_s: float = 5.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not key:
            raise ValueError("integration key must not be empty")
        self._http = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            headers={"X-Integration-Key": key},
            timeout=timeout_s,
            transport=transport,
        )

    async def _send(self, method: str, path: str, **kwargs: Any) -> Any:
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx.TimeoutException as err:
            raise IntegrationError(504, "the inference gateway timed out", True) from err
        except httpx.TransportError as err:
            raise IntegrationError(503, f"cannot reach the inference gateway: {err}", True) from err
        if not response.is_success:
            raise IntegrationError(
                response.status_code,
                f"the inference gateway answered {response.status_code}",
                is_retryable_status(response.status_code),
            )
        return response.json()

    async def status(self) -> dict:
        return await self._send("GET", "/status")

    async def set_allowance(self, run_id: str, job_id: str, tokens: int) -> dict:
        return await self._send(
            "PUT", f"/runs/{run_id}/allowance", json={"job_id": job_id, "tokens": tokens}
        )

    async def usage(self, run_id: str, job_id: str | None = None) -> dict:
        return await self._send(
            "GET", f"/runs/{run_id}/usage", params={"job_id": job_id} if job_id else None
        )

    async def aclose(self) -> None:
        await self._http.aclose()
