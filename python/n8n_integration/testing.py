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
