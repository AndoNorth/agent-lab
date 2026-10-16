class IntegrationError(Exception):
    """A failed call to an n8n integration webhook, already classified for retry."""

    def __init__(
        self, status: int, message: str, retryable: bool, retry_after_s: float | None = None
    ) -> None:
        super().__init__(f"{status}: {message}")
        self.status = status
        self.message = message
        self.retryable = retryable
        self.retry_after_s = retry_after_s


def is_retryable_status(status: int) -> bool:
    return status in (408, 429) or status >= 500
