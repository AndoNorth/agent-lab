import asyncio

from temporalio import activity
from temporalio.exceptions import ApplicationError

from n8n_integration.client import IntegrationCaller
from n8n_integration.errors import IntegrationError
from n8n_integration.temporal import to_application_error

_TICKET_KEYS = ("key", "summary", "type", "priority")


class Activities:
    """One method per workflow step, each with its final name and result shape.

    `fetch_ticket` calls n8n. The others return canned data in the integration contract's
    shape, so a later change only swaps what happens inside a method.
    """

    def __init__(self, n8n: IntegrationCaller, stub_delay_s: float) -> None:
        self._n8n = n8n
        self._delay = stub_delay_s

    @activity.defn
    async def fetch_ticket(self, ticket_key: str) -> dict:
        try:
            ticket = await self._n8n.call("jira-get-issue", {"ticket_key": ticket_key})
        except IntegrationError as err:
            raise to_application_error(err) from err
        missing = [k for k in _TICKET_KEYS if not isinstance(ticket, dict) or k not in ticket]
        if missing:
            raise ApplicationError(
                f"n8n ticket payload is missing: {', '.join(missing)}", type="InvalidIntegrationResponse", non_retryable=True
            )
        return ticket

    @activity.defn
    async def llm_plan(self, ticket: dict, feedback: str | None, max_tokens: int) -> dict:
        await asyncio.sleep(self._delay)
        return {
            "plan_md": f"## Plan for {ticket['key']}\n1. Read the affected code\n2. Make the change\n3. Add tests",
            "confidence": 0.9,
            "usage": {"input_tokens": 900, "output_tokens": 600},
            "rate_limit": {"tokens_remaining": 100_000, "tokens_reset_at": None},
        }

    @activity.defn
    async def llm_implement(self, ticket: dict, plan_md: str, feedback: str | None, max_tokens: int) -> dict:
        await asyncio.sleep(self._delay)
        return {
            "summary": f"Implements {ticket['key']} following the approved plan.",
            "files_changed": [{"path": "src/app.py", "additions": 24, "deletions": 3}],
            "diff": "--- a/src/app.py\n+++ b/src/app.py\n@@ -1,3 +1,24 @@\n+# change\n",
            "usage": {"input_tokens": 2_400, "output_tokens": 1_600},
            "rate_limit": {"tokens_remaining": 100_000, "tokens_reset_at": None},
        }

    @activity.defn
    async def open_mr(self, run_id: str, ticket_key: str, title: str, description: str, diff: str) -> dict:
        await asyncio.sleep(self._delay)
        suffix = run_id.rsplit("-", 1)[1]
        return {
            "mr_iid": 1,
            "web_url": f"http://gitlab.mock/acme/app/-/merge_requests/1?branch=agent/{ticket_key}-{suffix}",
            "branch": f"agent/{ticket_key}-{suffix}",
        }

    @activity.defn
    async def comment_ticket(self, ticket_key: str, body: str) -> dict:
        await asyncio.sleep(self._delay)
        return {"comment_id": "stub-1"}
