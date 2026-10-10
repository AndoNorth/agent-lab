from datetime import timedelta

from temporalio.exceptions import ApplicationError

from n8n_integration.errors import IntegrationError


def to_application_error(err: IntegrationError) -> ApplicationError:
    delay = timedelta(seconds=err.retry_after_s) if err.retry_after_s else None
    return ApplicationError(
        err.message,
        type="IntegrationError",
        non_retryable=not err.retryable,
        next_retry_delay=delay,
    )
