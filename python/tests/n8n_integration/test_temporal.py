from datetime import timedelta

from n8n_integration.errors import IntegrationError
from n8n_integration.temporal import to_application_error


def test_retryable_error_keeps_retrying_and_carries_retry_after():
    err = to_application_error(IntegrationError(429, "slow down", True, 12))

    assert err.non_retryable is False
    assert err.next_retry_delay == timedelta(seconds=12)
    assert err.type == "IntegrationError"
    assert "slow down" in str(err)


def test_non_retryable_error_stops_retries():
    err = to_application_error(IntegrationError(404, "no such ticket", False))

    assert err.non_retryable is True
    assert err.next_retry_delay is None
