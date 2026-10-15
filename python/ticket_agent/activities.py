import asyncio
import hashlib

from temporalio import activity
from temporalio.exceptions import ApplicationError

from n8n_integration.client import IntegrationCaller
from n8n_integration.errors import IntegrationError
from n8n_integration.temporal import to_application_error

_TICKET_KEYS = ("key", "summary", "type", "priority")
_PLAN_KEYS = ("plan_md", "confidence", "usage")
_IMPLEMENT_KEYS = ("summary", "files_changed", "diff", "usage")
# A cold Ollama model load takes about 15s, so an LLM hop gets longer than the 30s default.
# It stays inside the workflow's 60s start-to-close timeout for LLM activities.
_LLM_TIMEOUT_S = 55.0


class Activities:
    """One method per workflow step, each with its final name and result shape.

    `fetch_ticket`, `llm_plan` and `llm_implement` call n8n. The others return canned data in the
    integration contract's shape, so a later change only swaps what happens inside a method.
    """

    def __init__(self, n8n: IntegrationCaller, stub_delay_s: float) -> None:
        self._n8n = n8n
        self._delay = stub_delay_s

    async def _call(self, name: str, payload: dict, required: tuple[str, ...], timeout_s: float | None = None) -> dict:
        try:
            result = await self._n8n.call(name, payload, timeout_s)
        except IntegrationError as err:
            raise to_application_error(err) from err
        missing = [k for k in required if not isinstance(result, dict) or k not in result]
        if missing:
            raise ApplicationError(
                f"n8n {name} payload is missing: {', '.join(missing)}", type="InvalidIntegrationResponse", non_retryable=True
            )
        return result

    @activity.defn
    async def fetch_ticket(self, ticket_key: str) -> dict:
        return await self._call("jira-get-issue", {"ticket_key": ticket_key}, _TICKET_KEYS)

    @activity.defn
    async def llm_plan(self, ticket: dict, feedback: str | None, max_tokens: int) -> dict:
        payload = {"ticket": ticket, "feedback": feedback, "max_tokens": max_tokens}
        return await self._call("llm-plan", payload, _PLAN_KEYS, _LLM_TIMEOUT_S)

    @activity.defn
    async def llm_implement(self, ticket: dict, plan_md: str, feedback: str | None, max_tokens: int) -> dict:
        payload = {"ticket": ticket, "plan_md": plan_md, "feedback": feedback, "max_tokens": max_tokens}
        return await self._call("llm-implement", payload, _IMPLEMENT_KEYS, _LLM_TIMEOUT_S)

    @activity.defn
    async def open_mr(self, run_id: str, ticket_key: str, title: str, description: str, diff: str) -> dict:
        await asyncio.sleep(self._delay)
        suffix = run_id.rsplit("-", 1)[1]
        branch = f"agent/{ticket_key}-{suffix}"
        # ponytail: stands in for gitlab-create-mr. The MR is a function of the branch, so a second call
        # for the same run is the same MR, and the commit sha is the only thing a new diff changes.
        return {
            "mr_iid": 1,
            "web_url": f"http://gitlab.mock/acme/app/-/merge_requests/1?branch={branch}",
            "branch": branch,
            "commit_sha": hashlib.sha1(diff.encode()).hexdigest()[:8],
        }

    @activity.defn
    async def comment_ticket(self, ticket_key: str, body: str) -> dict:
        await asyncio.sleep(self._delay)
        return {"comment_id": "stub-1"}
