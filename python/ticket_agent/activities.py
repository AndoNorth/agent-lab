import asyncio
import re

from temporalio import activity
from temporalio.exceptions import ApplicationError

from n8n_integration.client import IntegrationCaller
from n8n_integration.errors import IntegrationError
from n8n_integration.runner import JobRunner
from n8n_integration.temporal import to_application_error

_TICKET_KEYS = ("id", "key", "title", "body", "labels", "acceptance_criteria")
_DIGEST_KEYS = ("default_branch", "files", "readme", "snippets")
_PLAN_KEYS = {"plan": ("plan_md", "confidence"), "questions": ("questions",)}
_MR_KEYS = ("id", "url", "branch", "state", "head_sha")
_RESULT_KEYS = ("outcome", "branch", "commit_count", "files_changed", "usage")
# Paths a ticket body names, so the plan prompt gets those files and not only the tree.
_PATH = re.compile(r"(?<![\w./-])((?:[\w-]+/)+[\w.-]+\.\w+|[\w-]+\.(?:py|md|sql|toml|json|ya?ml|txt))(?![\w/-])")


def hint_paths(ticket: dict, limit: int = 5) -> list[str]:
    found = dict.fromkeys(m.group(1) for m in _PATH.finditer(f"{ticket.get('title', '')}\n{ticket.get('body', '')}"))
    return list(found)[:limit]


class Activities:
    """One method per workflow step, each with its final name and result shape.

    The tracker and code host activities call a port operation at their own base URL, so they are
    blind to which backend answers. `llm_plan` goes to n8n's `int-llm-plan`, and `implement` to the
    agent runner, an internal service because a job of many minutes does not suit a webhook.
    """

    def __init__(
        self,
        tracker: IntegrationCaller,
        codehost: IntegrationCaller,
        llm: IntegrationCaller,
        runner: JobRunner,
        *,
        llm_timeout_s: float = 295.0,
        harness_timeout_s: float = 900.0,
        poll_interval_s: float = 3.0,
    ) -> None:
        self._tracker = tracker
        self._codehost = codehost
        self._llm = llm
        self._runner = runner
        self._llm_timeout_s = llm_timeout_s
        self._harness_timeout_s = harness_timeout_s
        self._poll_interval_s = poll_interval_s

    @staticmethod
    async def _call(
        port: IntegrationCaller, name: str, payload: dict, required: tuple[str, ...], timeout_s: float | None = None
    ) -> dict:
        try:
            result = await port.call(name, payload, timeout_s)
        except IntegrationError as err:
            raise to_application_error(err) from err
        missing = [k for k in required if not isinstance(result, dict) or k not in result]
        if missing:
            raise ApplicationError(
                f"{name} payload is missing: {', '.join(missing)}", type="InvalidIntegrationResponse", non_retryable=True
            )
        return result

    @activity.defn
    async def fetch_ticket(self, ticket_id: str) -> dict:
        return await self._call(self._tracker, "tracker-get-issue", {"ticket_id": ticket_id}, _TICKET_KEYS)

    @activity.defn
    async def sync_tracker_status(self, ticket_id: str, status: str) -> dict:
        return await self._call(self._tracker, "tracker-set-status", {"ticket_id": ticket_id, "status": status}, ("status",))

    @activity.defn
    async def get_digest(self, ticket: dict) -> dict:
        return await self._call(self._codehost, "codehost-get-digest", {"hint_paths": hint_paths(ticket)}, _DIGEST_KEYS)

    @activity.defn
    async def llm_plan(
        self,
        run_id: str,
        ticket: dict,
        digest: dict,
        feedback: str | None,
        answers: list[dict] | None,
        allow_questions: bool,
        max_tokens: int,
    ) -> dict:
        """A plan, or the questions a model asked instead (`outcome`: `plan` or `questions`)."""
        payload = {
            "run_id": run_id, "ticket": ticket, "digest": digest, "feedback": feedback, "answers": answers,
            "allow_questions": allow_questions, "max_tokens": max_tokens,
        }
        result = await self._call(self._llm, "llm-plan", payload, ("outcome", "usage"), self._llm_timeout_s)
        outcome = result["outcome"]
        missing = [k for k in _PLAN_KEYS.get(outcome, ()) if k not in result]
        if outcome not in _PLAN_KEYS or missing:
            detail = f"is missing: {', '.join(missing)}" if missing else f"has unknown outcome {outcome!r}"
            raise ApplicationError(f"llm-plan payload {detail}", type="InvalidIntegrationResponse", non_retryable=True)
        return result

    @activity.defn
    async def implement(
        self,
        run_id: str,
        job_id: str,
        ticket: dict,
        plan_md: str,
        feedback: str | None,
        base: str,
        branch: str,
        max_tokens: int,
        answers: list[dict] | None = None,
        allow_questions: bool = False,
    ) -> dict:
        """Starts the runner job and polls it. Every job outcome is a result, only infrastructure faults raise."""
        job = {
            "job_id": job_id, "run_id": run_id, "repo": {"base": base, "branch": branch}, "ticket": ticket,
            "plan_md": plan_md, "feedback": feedback, "answers": answers, "allow_questions": allow_questions,
            "limits": {"max_tokens": max(max_tokens, 1), "timeout_s": self._harness_timeout_s},
        }
        try:
            await self._runner.start(job)
            while True:
                activity.heartbeat(job_id)
                state = await self._runner.get(job_id)
                if state["state"] == "done":
                    return self._checked(state["result"])
                if state["state"] in ("lost", "cancelled"):
                    raise ApplicationError(f"agent runner job {job_id} is {state['state']}", type="JobLost")
                await asyncio.sleep(self._poll_interval_s)
        except IntegrationError as err:
            raise to_application_error(err) from err
        except asyncio.CancelledError:
            # The workflow stopped waiting, so the harness must not keep running on the GPU.
            await asyncio.shield(self._runner.cancel(job_id))
            raise

    @staticmethod
    def _checked(result: dict) -> dict:
        missing = [k for k in _RESULT_KEYS if k not in result]
        if missing:
            raise ApplicationError(
                f"agent runner result is missing: {', '.join(missing)}", type="InvalidIntegrationResponse", non_retryable=True
            )
        return result

    @activity.defn
    async def open_mr(self, ticket_id: str, branch: str, title: str, body: str) -> dict:
        payload = {"ticket_id": ticket_id, "branch": branch, "title": title, "body": body}
        return await self._call(self._codehost, "codehost-open-mr", payload, _MR_KEYS)

    @activity.defn
    async def comment_mr(self, mr_id: str, body: str, marker: str) -> dict:
        return await self._call(self._codehost, "codehost-comment-mr", {"mr_id": mr_id, "body": body, "marker": marker}, ("comment_id",))

    @activity.defn
    async def comment_ticket(self, ticket_id: str, body: str, marker: str) -> dict:
        return await self._call(self._tracker, "tracker-comment", {"ticket_id": ticket_id, "body": body, "marker": marker}, ("comment_id",))

    @property
    def all(self) -> list:
        return [
            self.fetch_ticket, self.sync_tracker_status, self.get_digest, self.llm_plan, self.implement,
            self.open_mr, self.comment_mr, self.comment_ticket,
        ]
