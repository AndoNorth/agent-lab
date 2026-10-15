from typing import Any, Protocol

import httpx

from n8n_integration.errors import IntegrationError, is_retryable_status


class IntegrationCaller(Protocol):
    async def call(self, name: str, payload: dict, timeout_s: float | None = None) -> Any: ...


class IntegrationClient:
    """Calls n8n integration webhooks (`/webhook/int/<name>`) and classifies failures."""

    def __init__(
        self,
        base_url: str,
        key: str,
        timeout_s: float = 30.0,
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

    async def call(self, name: str, payload: dict, timeout_s: float | None = None) -> Any:
        try:
            response = await self._http.post(
                f"/webhook/int/{name}", json=payload, timeout=timeout_s if timeout_s is not None else httpx.USE_CLIENT_DEFAULT
            )
        except httpx.TimeoutException as err:
            raise IntegrationError(504, f"timeout calling {name}", True) from err
        except httpx.TransportError as err:
            raise IntegrationError(503, f"cannot reach n8n: {err}", True) from err
        if response.is_success:
            try:
                return response.json()
            except ValueError as err:
                raise IntegrationError(502, f"{name} returned a non-JSON response", False) from err
        raise self._error_from(response)

    async def aclose(self) -> None:
        await self._http.aclose()

    @staticmethod
    def _error_from(response: httpx.Response) -> IntegrationError:
        try:
            err = response.json()["error"]
            return IntegrationError(
                int(err.get("status", response.status_code)),
                str(err.get("message", "")),
                bool(err["retryable"]),
                err.get("retry_after_s"),
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            return IntegrationError(
                response.status_code,
                response.text[:200] or response.reason_phrase,
                is_retryable_status(response.status_code),
            )
