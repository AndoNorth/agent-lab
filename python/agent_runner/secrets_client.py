import httpx


class SecretsClient:
    """Redeems a single-use secret handle at the wrapper. The wrapper authenticates the runner by the redeem-only key, which opens nothing else."""

    def __init__(
        self, base_url: str, key: str, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        self._base_url, self._key, self._transport = base_url.rstrip("/"), key, transport

    async def redeem(self, handle: str) -> str | None:
        """The secret value, or None when the handle is unknown, spent or expired."""
        async with httpx.AsyncClient(transport=self._transport, timeout=10.0) as http:
            response = await http.post(
                f"{self._base_url}/secrets/{handle}/redeem",
                headers={"X-Integration-Key": self._key},
            )
        if response.status_code == 404:
            return None
        if response.status_code != 200:
            # Neither the URL (it holds the handle) nor the body goes into the message.
            raise RuntimeError(f"the wrapper answered {response.status_code} to a secret redeem")
        return response.json()["value"]
