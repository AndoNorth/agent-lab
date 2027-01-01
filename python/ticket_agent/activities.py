import asyncio
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime

import httpx
from temporalio import activity
from temporalio.exceptions import ApplicationError

import targets
from agent_runner import confidence as auto_confidence
from agent_runner.spec import AUTO_THRESHOLD, check_spec_json, render_md
from engine_version import engine_version
from n8n_integration.client import IntegrationCaller
from n8n_integration.errors import IntegrationError
from n8n_integration.gateway import GatewayCaller
from n8n_integration.runner import JobRunner
from n8n_integration.temporal import to_application_error
from ticket_agent import mr as mr_text
from ticket_agent.registry import Registry, RegistryError, overlapping, spec_parts

_TICKET_KEYS = ("id", "key", "title", "body", "labels", "acceptance_criteria")
_DIGEST_KEYS = ("default_branch", "files", "readme", "snippets")
# `budget` is a plan call the gateway refused because the job's allowance was spent.
_PLAN_KEYS = {"plan": ("plan_md", "confidence"), "questions": ("questions",), "budget": ()}
_MR_KEYS = ("id", "url", "branch", "state", "head_sha")
# The preflight script only inspects the host, so it gets far less than a model session.
PREFLIGHT_TIMEOUT_S = 120
# Each verify command of a baseline gets this long. A suite that needs more is recorded `incomplete`.
BASELINE_TIMEOUT_S = 1200
# A run's workspace events keep the newest this many, well under the artifact store's size limit at 500 characters a text.
MAX_WORKSPACE_EVENTS = 100
_RESULT_KEYS = ("outcome", "branch", "commit_count", "files_changed", "usage")
# Paths a ticket body names, so the plan prompt gets those files and not only the tree.
_PATH = re.compile(
    r"(?<![\w./-])((?:[\w-]+/)+[\w.-]+\.\w+|[\w-]+\.(?:py|md|sql|toml|json|ya?ml|txt))(?![\w/-])"
)


_CONFIDENCE = {"high": 0.9, "medium": 0.6, "low": 0.3}


def _project(target: dict | None) -> dict:
    """The code host project for a call, when the run's target names one. Without it the n8n default project applies."""
    return {"project": target["project"]} if target and target.get("project") else {}


def _require_green(target: dict | None) -> bool:
    try:
        return bool(target) and targets.load().get(target["id"]).baseline_require_green
    except targets.TargetError:
        return False


def _repo(base: str, branch: str, target: dict | None) -> dict:
    """The job's repo: the target id and working directory travel, and the runner resolves the rest from its registry."""
    repo = {"base": base, "branch": branch}
    if target:
        repo["target"] = target["id"]
        repo["workdir"] = target.get("workdir", "")
    return repo


def confidence_score(value) -> float:
    """The gate and the web page show confidence as a number between 0 and 1, so a session's word for it is mapped."""
    if isinstance(value, bool):
        return 0.6
    if isinstance(value, str):
        if value.strip().lower() in _CONFIDENCE:
            return _CONFIDENCE[value.strip().lower()]
        try:
            value = float(value)
        except (ValueError, OverflowError):
            return 0.6
    if isinstance(value, int):
        # Clamped before any float(), which overflows on a huge int.
        return 1.0 if value >= 1 else 0.0
    if isinstance(value, float) and value == value:
        return min(max(value, 0.0), 1.0)
    return 0.6


def rate_limited(blocked_until: str) -> ApplicationError:
    """The shared inference limit is in force. Not retried: the run pauses until the person resumes it after `blocked_until`."""
    return ApplicationError(
        f"the shared inference limit is reached until {blocked_until}",
        blocked_until,
        type="LlmRateLimited",
        non_retryable=True,
    )


def _counts(result: dict) -> dict:
    """The model turns, tool calls and tool use a runner job reports, which the workflow puts on the step's row, and the workspace
    build it ran in, which the workflow records once per run."""
    return {
        k: result[k]
        for k in ("turns", "tool_calls", "tool_use", "workspace")
        if result.get(k) is not None
    }


def _session_failed(message: str, error_type: str, result: dict) -> ApplicationError:
    """A failed session still spent what it used, so the usage rides along in the details for the workflow to count."""
    usage = result.get("usage") or {}
    spent = any(v for k, v in usage.items() if k.endswith("_tokens"))
    lost = result.get("attempts_usage")
    detail = {
        **({"usage": usage, **_counts(result)} if spent else {}),
        **({"attempts_usage": lost} if lost else {}),
    }
    details = [detail] if detail else []
    return ApplicationError(message, *details, type=error_type, non_retryable=True)


def hint_paths(ticket: dict, limit: int = 5) -> list[str]:
    found = dict.fromkeys(
        m.group(1) for m in _PATH.finditer(f"{ticket.get('title', '')}\n{ticket.get('body', '')}")
    )
    return list(found)[:limit]


_TRACKER_WRITES = ("tracker-comment", "tracker-set-status")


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
        gateway: GatewayCaller | None = None,
        llm_timeout_s: float = 295.0,
        harness_timeout_s: float = 900.0,
        poll_interval_s: float = 3.0,
        wrapper_url: str | None = None,
        wrapper_key: str = "",
        artifact_key: str = "",
        registry: Registry | None = None,
        in_flight: Callable[[str], list[dict]] | None = None,
    ) -> None:
        # None leaves handles to expire on their own, which only a test without a wrapper wants.
        self._wrapper_url = wrapper_url.rstrip("/") if wrapper_url else None
        self._wrapper_key = wrapper_key
        self._tracker = tracker
        self._codehost = codehost
        self._llm = llm
        self._runner = runner
        # None leaves the model calls unmetered, which only a test without a gateway wants.
        self._gateway = gateway
        self._llm_timeout_s = llm_timeout_s
        self._harness_timeout_s = harness_timeout_s
        self._poll_interval_s = poll_interval_s
        self._artifact_key = artifact_key
        # None accepts any domain or need, which is a workspace with no `domains.yaml` to check against.
        self._registry = registry
        # The other runs in flight and the domains they name, as `{run_id, domains}`. Empty until a run registry exists.
        self._in_flight = in_flight or (lambda run_id: [])

    @staticmethod
    async def _call(
        port: IntegrationCaller,
        name: str,
        payload: dict,
        required: tuple[str, ...],
        timeout_s: float | None = None,
    ) -> dict:
        try:
            result = await port.call(name, payload, timeout_s)
        except IntegrationError as err:
            raise to_application_error(err) from err
        # A read-only tracker answers a write with the read-only result, which carries none of the keys of a write.
        read_only = (
            name in _TRACKER_WRITES and isinstance(result, dict) and result.get("read_only") is True
        )
        missing = [k for k in required if not isinstance(result, dict) or k not in result]
        if missing and not read_only:
            raise ApplicationError(
                f"{name} payload is missing: {', '.join(missing)}",
                type="InvalidIntegrationResponse",
                non_retryable=True,
            )
        return result

    async def _admit(self, run_id: str, job_id: str, tokens: int) -> None:
        """Before a model call: gives the job its token allowance, and raises `LlmRateLimited` while the shared limit holds.

        The allowance is set once per job, so a retried attempt sees what the earlier ones spent.
        """
        if self._gateway is None:
            return
        try:
            await self._gateway.set_allowance(run_id, job_id, max(tokens, 1))
            blocked = (await self._gateway.status()).get("blocked_until")
        except IntegrationError as err:
            raise to_application_error(err) from err
        if blocked:
            raise rate_limited(blocked)

    async def _ledger(self, run_id: str, job_id: str) -> dict | None:
        """What the gateway counted for a job, or None when it counted nothing, in which case the caller's own figure stands."""
        if self._gateway is None:
            return None
        try:
            used = await self._gateway.usage(run_id, job_id)
        except IntegrationError as err:
            raise to_application_error(err) from err
        return used if used.get("requests") else None

    @staticmethod
    def _ledger_usage(used: dict, model: str | None) -> dict:
        usage = {
            "input_tokens": used["input_tokens"],
            "output_tokens": used["output_tokens"],
            "model": model,
        }
        return {**usage, "estimated": True} if used.get("estimated") else usage

    @activity.defn
    async def fetch_ticket(self, ticket_id: str) -> dict:
        ticket = await self._call(
            self._tracker, "tracker-get-issue", {"ticket_id": ticket_id}, _TICKET_KEYS
        )
        # The start fails open when the tracker cannot be read, and the author's association may have changed since,
        # so this read is what keeps a stranger's issue body from the agent: the body is its prompt.
        if reason := ticket.get("start_refusal"):
            raise ApplicationError(reason, type="TicketRefused", non_retryable=True)
        return ticket

    @activity.defn
    async def revoke_secret(self, handle: str) -> bool:
        """Drops a run's token handle at the wrapper once the run is over. The handle is never logged."""
        if not self._wrapper_url:
            return False
        async with httpx.AsyncClient(timeout=10.0) as http:
            response = await http.delete(
                f"{self._wrapper_url}/secrets/{handle}",
                headers={"X-Integration-Key": self._wrapper_key},
            )
        if response.status_code != 204:
            raise RuntimeError(f"the wrapper answered {response.status_code} to a secret revoke")
        return True

    @activity.defn
    async def sync_tracker_status(self, ticket_id: str, status: str) -> dict:
        return await self._call(
            self._tracker,
            "tracker-set-status",
            {"ticket_id": ticket_id, "status": status},
            ("status",),
        )

    @activity.defn
    async def get_digest(self, ticket: dict, target: dict | None = None) -> dict:
        return await self._call(
            self._codehost,
            "codehost-get-digest",
            {"hint_paths": hint_paths(ticket), **_project(target)},
            _DIGEST_KEYS,
        )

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
        job_id: str | None = None,
    ) -> dict:
        """A plan, or the questions a model asked instead (`outcome`: `plan` or `questions`), or `budget` when the gateway
        refused the call because the job's allowance was spent."""
        if job_id:
            await self._admit(run_id, job_id, max_tokens)
        payload = {
            "run_id": run_id,
            "job_id": job_id,
            "ticket": ticket,
            "digest": digest,
            "feedback": feedback,
            "answers": answers,
            "allow_questions": allow_questions,
            "max_tokens": max_tokens,
        }
        try:
            result = await self._call_llm(payload)
        except IntegrationError as err:
            if job_id and err.status == 402:
                used = await self._ledger(run_id, job_id)
                return {
                    "outcome": "budget",
                    "usage": self._ledger_usage(
                        used or {"input_tokens": 0, "output_tokens": 0}, None
                    ),
                }
            if job_id and err.status == 429 and self._gateway is not None:
                # A 429 while the shared limit is in force pauses the run. One from a full queue is an ordinary retry.
                try:
                    blocked = (await self._gateway.status()).get("blocked_until")
                except IntegrationError:
                    blocked = None
                if blocked:
                    raise rate_limited(blocked) from err
            raise to_application_error(err) from err
        if job_id and (used := await self._ledger(run_id, job_id)):
            # The ledger is the authority on what the job spent, the reply's own usage covers only its last call.
            result["usage"] = self._ledger_usage(used, result["usage"].get("model"))
        return result

    async def _call_llm(self, payload: dict) -> dict:
        result = await self._llm.call("llm-plan", payload, self._llm_timeout_s)
        missing = [
            k for k in ("outcome", "usage") if not isinstance(result, dict) or k not in result
        ]
        if missing:
            raise ApplicationError(
                f"llm-plan payload is missing: {', '.join(missing)}",
                type="InvalidIntegrationResponse",
                non_retryable=True,
            )
        outcome = result["outcome"]
        missing = [k for k in _PLAN_KEYS.get(outcome, ()) if k not in result]
        if outcome not in _PLAN_KEYS or missing:
            detail = (
                f"is missing: {', '.join(missing)}"
                if missing
                else f"has unknown outcome {outcome!r}"
            )
            raise ApplicationError(
                f"llm-plan payload {detail}", type="InvalidIntegrationResponse", non_retryable=True
            )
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
        secret_handle: str | None = None,
        claude_model: str | None = None,
        target: dict | None = None,
        claude_effort: str | None = None,
    ) -> dict:
        """Starts the runner job and polls it. Every job outcome is a result, only infrastructure faults raise."""
        job = {
            "job_id": job_id,
            "run_id": run_id,
            "repo": _repo(base, branch, target),
            "ticket": ticket,
            "plan_md": plan_md,
            "feedback": feedback,
            "answers": answers,
            "allow_questions": allow_questions,
            "secret_handle": secret_handle,
            "claude_model": claude_model,
            "claude_effort": claude_effort,
            "limits": {"max_tokens": max(max_tokens, 1), "timeout_s": self._harness_timeout_s},
        }
        return await self._run_job(run_id, job_id, job)

    async def _run_job(self, run_id: str, job_id: str, job: dict) -> dict:
        """Starts a runner job and polls it to its result."""
        # A job on its own Claude token never goes through the gateway, so the shared limit and its allowance do not apply.
        if not job.get("secret_handle") and job.get("kind") not in ("preflight", "baseline"):
            await self._admit(run_id, job_id, job["limits"]["max_tokens"])
        try:
            await self._runner.start(job)
            while True:
                activity.heartbeat(job_id)
                state = await self._runner.get(job_id)
                if state["state"] == "done":
                    result = await self._settled(run_id, job_id, self._checked(state["result"]))
                    # The texts stay out of the workflow's history: only the run's workspace events keep them.
                    if examples := result.pop("refusal_examples", None):
                        await self._record_refusals(run_id, job_id, examples)
                    return result
                if state["state"] in ("lost", "cancelled"):
                    # Retried by the activity's policy, so the workflow gets every lost attempt if none of the later ones returns.
                    raise ApplicationError(
                        f"agent runner job {job_id} is {state['state']}",
                        {"attempts_usage": state.get("attempts") or []},
                        type="JobLost",
                    )
                await asyncio.sleep(self._poll_interval_s)
        except IntegrationError as err:
            raise to_application_error(err) from err
        except asyncio.CancelledError:
            # The workflow stopped waiting, so the harness must not keep running on the GPU.
            await asyncio.shield(self._runner.cancel(job_id))
            raise

    @activity.defn
    async def prepare(self, run_id: str, target: dict | None, max_age_h: float) -> dict:
        """Pins the commit the run works from and records it in run.json. A pin is never moved: a retry reads it back."""
        if not target:
            return {"skipped": "the run has no target"}
        try:
            existing = await self._runner.artifact(run_id, "run.json")
            if existing and (pinned := json.loads(existing["content"])).get("base_sha"):
                return pinned
            pin = await self._runner.prepare(run_id, target["id"], max_age_h)
            if pin.get("base_sha") and self._artifact_key:
                record = {
                    "run_id": run_id,
                    "target": target["id"],
                    "engine_version": engine_version(),
                    **pin,
                }
                await self._runner.put_artifact(
                    run_id, "run.json", json.dumps(record), "prepare", self._artifact_key
                )
            return pin
        except IntegrationError as err:
            raise to_application_error(err) from err

    @activity.defn
    async def baseline(self, run_id: str, job_id: str, target: dict | None) -> dict:
        """Runs the target's verify commands on the pinned commit with no model and stores `baseline.json`. A red base is a
        result. `status` is `none` when there was nothing to run and `unavailable` when the job could not take it, and the
        run goes on either way, unless the target requires a green base (`require_green`)."""
        require = _require_green(target)
        if not target:
            return {"status": "none", "reason": "the run has no target", "require_green": require}
        try:
            pin = await self._runner.artifact(run_id, "run.json")
        except IntegrationError as err:
            raise to_application_error(err) from err
        base_sha = json.loads(pin["content"]).get("base_sha") if pin else None
        if not base_sha:
            return {
                "status": "none",
                "reason": "the run has no pinned commit",
                "require_green": require,
            }
        job = {
            "job_id": job_id,
            "run_id": run_id,
            "kind": "baseline",
            "repo": _repo("main", f"agent/{job_id}"[:100], target),
            "ticket": {},
            "plan_md": "",
            "base_sha": base_sha,
            "limits": {"max_tokens": 1, "timeout_s": BASELINE_TIMEOUT_S},
        }
        result = await self._run_job(run_id, job_id, job)
        if result.get("outcome") != "done":
            failure = result.get("failure") or {}
            return {
                "status": "unavailable",
                "reason": failure.get("message") or "the baseline job failed",
                "require_green": require,
            }
        if not result.get("artifact"):
            return {
                "status": "none",
                "reason": result.get("summary") or "no verify commands",
                "require_green": require,
            }
        return {**result["artifact"]["head"], "artifact": result["artifact"]["name"]}

    @activity.defn
    async def investigate(
        self,
        run_id: str,
        job_id: str,
        ticket: dict,
        feedback: str | None,
        max_tokens: int,
        secret_handle: str | None,
        claude_model: str | None = None,
        target: dict | None = None,
        claude_effort: str | None = None,
    ) -> dict:
        """A read only session at the pinned commit that stores `investigation.md`. The result names the artifact."""
        try:
            pin = await self._runner.artifact(run_id, "run.json")
        except IntegrationError as err:
            raise to_application_error(err) from err
        base_sha = json.loads(pin["content"]).get("base_sha") if pin else None
        job = {
            "job_id": job_id,
            "run_id": run_id,
            "kind": "investigate",
            # An investigation never pushes, so this branch only has to be a valid name.
            "repo": _repo("main", f"agent/{job_id}"[:100], target),
            "ticket": ticket,
            "plan_md": "",
            "base_sha": base_sha,
            "feedback": feedback,
            "secret_handle": secret_handle,
            "claude_model": claude_model,
            "claude_effort": claude_effort,
            "limits": {"max_tokens": max(max_tokens, 1), "timeout_s": self._harness_timeout_s},
        }
        result = await self._run_job(run_id, job_id, job)
        failure = result.get("failure") or {}
        if result.get("outcome") == "interrupted":
            if failure.get("reason") == "budget":
                return {"outcome": "budget", "usage": result["usage"], **_counts(result)}
            if result.get("blocked_until"):
                raise rate_limited(result["blocked_until"])
        if result.get("outcome") != "done" or not result.get("artifact"):
            raise _session_failed(
                f"the investigation failed: {failure.get('message') or result.get('outcome')}",
                "InvestigationFailed",
                result,
            )
        return {
            "outcome": "done",
            "artifact": result["artifact"],
            "usage": result["usage"],
            **_counts(result),
        }

    @activity.defn
    async def shape(
        self,
        run_id: str,
        job_id: str,
        ticket: dict,
        revise: bool,
        max_tokens: int,
        secret_handle: str | None,
        claude_model: str | None = None,
        target: dict | None = None,
        claude_effort: str | None = None,
        spec_template: str | None = None,
        spec_destination: str | None = None,
    ) -> dict:
        """A read only session that stores `decisions.json` and `spec.md`. The result names both."""
        try:
            pin = await self._runner.artifact(run_id, "run.json")
        except IntegrationError as err:
            raise to_application_error(err) from err
        base_sha = json.loads(pin["content"]).get("base_sha") if pin else None
        job = {
            "job_id": job_id,
            "run_id": run_id,
            "kind": "shape",
            "repo": _repo("main", f"agent/{job_id}"[:100], target),
            "ticket": ticket,
            "plan_md": "",
            "base_sha": base_sha,
            "revise": revise,
            "secret_handle": secret_handle,
            "claude_model": claude_model,
            "claude_effort": claude_effort,
            "limits": {"max_tokens": max(max_tokens, 1), "timeout_s": self._harness_timeout_s},
        }
        if spec_template:
            job["spec_template"] = spec_template
        if spec_destination:
            job["spec_destination"] = spec_destination
        result = await self._run_job(run_id, job_id, job)
        failure = result.get("failure") or {}
        if result.get("outcome") == "interrupted":
            if failure.get("reason") == "budget":
                return {"outcome": "budget", "usage": result["usage"], **_counts(result)}
            if result.get("blocked_until"):
                raise rate_limited(result["blocked_until"])
        if result.get("outcome") != "done" or not result.get("artifacts"):
            raise _session_failed(
                f"the shape session failed: {failure.get('message') or result.get('outcome')}",
                "ShapeFailed",
                result,
            )
        return {
            "outcome": "done",
            "artifacts": result["artifacts"],
            "usage": result["usage"],
            **_counts(result),
        }

    @activity.defn
    async def check_spec(self, run_id: str, version: int) -> dict:
        """Reads a stored spec for its gate: the body that becomes the plan, what blocks or warns about its `factory` block
        against the workspace registry, and the other runs in flight that share a domain."""
        try:
            stored = await self._runner.artifact(run_id, "spec.md", version)
            # A spec.json, once the engine writes one, is the spec: `implement` reads its rendering, never a
            # separate spec.md that could drift from it. `version` numbers spec.md, so the newest spec.json is read.
            contract = await self._runner.artifact(run_id, "spec.json", None)
        except IntegrationError as err:
            raise to_application_error(err) from err
        if contract is not None:
            try:
                spec = check_spec_json(contract["content"])
            except ValueError as err:
                return {
                    "plan_md": "",
                    "problems": [f"spec.json: {err}"],
                    "warnings": [],
                    "overlaps": [],
                }
            stored = {"content": render_md(spec)}
            blocking = [f"must-ask decision {d} is not answered" for d in spec.blocking()]
        else:
            blocking = []
        if stored is None:
            raise ApplicationError(
                "the spec is not stored", type="spec_missing", non_retryable=True
            )
        try:
            factory, body = spec_parts(stored["content"])
        except RegistryError as err:
            return {"plan_md": "", "problems": [str(err)], "warnings": [], "overlaps": []}
        problems = blocking + (self._registry.problems(factory) if self._registry else [])
        warnings = self._registry.warnings(factory) if self._registry else []
        return {
            "plan_md": body,
            "problems": problems,
            "warnings": warnings,
            "overlaps": overlapping(factory.get("domains") or [], self._in_flight(run_id)),
        }

    @activity.defn
    async def save_spec(self, run_id: str, ticket_id: str, version: int, template: str) -> dict:
        """Saves the approved spec of a spec-only run on the ticket as a comment, which names the run that keeps the whole
        spec. A later run on the ticket reads it from the run, so the comment is for the people who read the ticket."""
        checked = await self.check_spec(run_id, version)
        if checked["problems"]:
            raise ApplicationError(
                "the spec has problems: " + "; ".join(checked["problems"]),
                type="spec_invalid",
                non_retryable=True,
            )
        sent = await self.comment_ticket(
            ticket_id,
            mr_text.spec_comment(run_id, template, checked["plan_md"]),
            mr_text.marker(run_id, "spec"),
        )
        return {"spec_md_version": version, "comment_id": sent.get("comment_id")}

    @activity.defn
    async def use_spec(self, run_id: str, from_run: str, ticket_id: str) -> dict:
        """Files the spec a spec-only run saved under this run, so the run starts from it, and reads it as `check_spec` does.

        The spec is copied, never shared, so this run's record holds what it built from. The copy says it goes on into a pipeline."""
        try:
            pin = await self._runner.artifact(from_run, "run.json")
            record = json.loads(pin["content"]) if pin else {}
            saved = record.get("spec_saved")
            if (
                record.get("ticket_id") != ticket_id
                or record.get("outcome") != "completed"
                or not saved
            ):
                raise ApplicationError(
                    f"run {from_run} saved no spec for ticket {ticket_id}",
                    type="spec_not_saved",
                    non_retryable=True,
                )
            md = await self._runner.artifact(from_run, "spec.md", saved["spec_md_version"])
            contract = await self._runner.artifact(from_run, "spec.json", None)
            if md is None or contract is None:
                raise ApplicationError(
                    f"run {from_run} no longer holds its spec",
                    type="spec_missing",
                    non_retryable=True,
                )
            spec = json.loads(contract["content"])
            spec["destination"] = "pipeline"
            stored = await self._runner.put_artifact(
                run_id, "spec.md", md["content"], "shape", self._artifact_key
            )
            copies = [("spec.json", json.dumps(spec, indent=1))]
            for name in ("decisions.json",):
                other = await self._runner.artifact(from_run, name, None)
                if other is not None:
                    copies.append((name, other["content"]))
            for fig in spec.get("figures", []):
                for name in (fig.get("source"), fig.get("image")):
                    other = await self._runner.artifact(from_run, name, None) if name else None
                    if other is not None:
                        copies.append((name, other["content"]))
            for name, content in copies:
                await self._runner.put_artifact(run_id, name, content, "shape", self._artifact_key)
        except IntegrationError as err:
            raise to_application_error(err) from err
        return {**(await self.check_spec(run_id, stored["version"])), "from_run": from_run}

    @activity.defn
    async def record_answers(
        self,
        run_id: str,
        round_no: int,
        answers: list[dict],
        figure_notes: list[dict] | None = None,
    ) -> dict:
        """Stores a person's answers to one round of decisions as the next `answers` version."""
        if not self._artifact_key:
            return {"skipped": "no artifact key"}
        body = {
            "round": round_no,
            "answers": [
                {
                    "decision_id": a["decision_id"],
                    "option_id": a.get("option_id") or None,
                    "text": a.get("text") or None,
                    "kept_recommendation": bool(a.get("kept_recommendation")),
                    "answered_by": a.get("answered_by", "person"),
                }
                for a in answers
            ],
        }
        if figure_notes:
            body["figure_notes"] = [
                {"figure_id": n["figure_id"], "text": n["text"].strip()} for n in figure_notes
            ]
        try:
            await self._runner.put_artifact(
                run_id, "answers.json", json.dumps(body), "answer_decisions", self._artifact_key
            )
        except IntegrationError as err:
            raise to_application_error(err) from err
        return {"recorded": True}

    @activity.defn
    async def auto_review(self, run_id: str, turn: int, threshold: float = AUTO_THRESHOLD) -> dict:
        """One auto mode review of the newest `spec.json`: the engine derives its confidence from the decisions'
        evidence. At or above `threshold` the agent accepts the spec, answering each waiting `ask` decision with its
        recommendation, must-ask ones included, as a new version. Below it only the decisions no must-ask mark
        reserves for a person are answered, so the next round folds them in and the gaps are named."""
        if not self._artifact_key:
            return {"skipped": "no artifact key"}
        try:
            stored = await self._runner.artifact(run_id, "spec.json", None)
            if stored is None:
                return {"skipped": "no spec.json"}
            spec = check_spec_json(stored["content"])
            result = auto_confidence.review(spec, threshold)
            waiting = [d for d in spec.decisions if d.tier == "ask" and d.status != "closed"]
            if result.accepted:
                accepted = auto_confidence.accept(spec, result, turn, threshold)
                answering = waiting
            else:
                accepted = None
                answering = [d for d in waiting if not d.must_ask]
            if answering:
                body = {
                    "round": turn,
                    "answers": [
                        {
                            "decision_id": d.id,
                            "option_id": d.recommended,
                            "text": None,
                            "kept_recommendation": True,
                            "answered_by": "agent",
                        }
                        for d in answering
                    ],
                }
                await self._runner.put_artifact(
                    run_id, "answers.json", json.dumps(body), "auto_review", self._artifact_key
                )
            if accepted is not None:
                await self._runner.put_artifact(
                    run_id,
                    "spec.json",
                    accepted.model_dump_json(indent=1, exclude_none=True),
                    "auto_review",
                    self._artifact_key,
                )
        except IntegrationError as err:
            raise to_application_error(err) from err
        except ValueError as err:
            return {"skipped": f"spec.json: {err}"}
        return {
            "accepted": result.accepted,
            "confidence": result.confidence,
            "gaps": result.gaps,
            "answered": [d.id for d in answering],
        }

    @activity.defn
    async def record_run(self, run_id: str, record: dict) -> dict:
        """Stores the run's end record as the last `run.json` version, keeping what `prepare` pinned (base sha, target)."""
        if not self._artifact_key:
            return {"skipped": "no artifact key"}
        try:
            existing = await self._runner.artifact(run_id, "run.json")
            pinned = json.loads(existing["content"]) if existing else {}
            body = {
                **pinned,
                "run_id": run_id,
                "engine_version": engine_version(),
                # When the record was written, which the metrics database files the run under.
                "recorded_at": datetime.now(UTC).isoformat(),
                **record,
            }
            await self._runner.put_artifact(
                run_id, "run.json", json.dumps(body), "end", self._artifact_key
            )
        except IntegrationError as err:
            raise to_application_error(err) from err
        await self._index_metrics(run_id)
        return {"recorded": True}

    async def _record_refusals(self, run_id: str, job_id: str, examples: list[dict]) -> None:
        """Adds a job's example refusals to the run's `workspace-events.json`, replacing any an earlier attempt of the
        activity stored for the same job. Best effort: a refused write is a warning, never a failed step."""
        if not self._artifact_key:
            return
        step = job_id.removeprefix(f"{run_id}-").rsplit("-", 1)[0]
        at = datetime.now(UTC).isoformat()
        try:
            existing = await self._runner.artifact(run_id, "workspace-events.json")
            events = [
                e
                for e in (json.loads(existing["content"]) if existing else {}).get("events", [])
                if e.get("job_id") != job_id
            ]
            events += [
                {
                    "rule": e.get("rule"),
                    "job_id": job_id,
                    "step": step,
                    "input": e.get("input"),
                    "message": e.get("message"),
                    "at": at,
                }
                for e in examples
                if e.get("rule")
            ]
            await self._runner.put_artifact(
                run_id,
                "workspace-events.json",
                json.dumps({"events": events[-MAX_WORKSPACE_EVENTS:]}),
                step,
                self._artifact_key,
                job_id,
            )
        except (IntegrationError, ValueError) as err:
            activity.logger.warning("workspace events of %s not stored: %s", job_id, err)
            return
        await self._index_metrics(run_id)

    async def _index_metrics(self, run_id: str) -> None:
        """Asks the wrapper to index the run's artifacts in its metrics database. Best effort: the rebuild command
        catches up on a run whose nudge was lost, so a wrapper that is down never fails the activity."""
        if not self._wrapper_url:
            return
        try:
            async with httpx.AsyncClient(timeout=10.0) as http:
                response = await http.post(
                    f"{self._wrapper_url}/metrics/runs/{run_id}",
                    headers={"X-Integration-Key": self._wrapper_key},
                )
        except httpx.HTTPError as err:
            activity.logger.warning("could not index %s in the metrics database: %s", run_id, err)
            return
        if response.status_code >= 300:
            activity.logger.warning(
                "the wrapper answered %s to indexing %s", response.status_code, run_id
            )

    @activity.defn
    async def record_reopens(self, run_id: str, decisions: list[str]) -> dict:
        """Stores a person's request to ask decisions again as the next `reopens` version. The engine asks them in the
        next round, and an answer stored after this one settles them again."""
        if not self._artifact_key:
            return {"skipped": "no artifact key"}
        try:
            newest = await self._runner.artifact(run_id, "answers.json", None)
            body = {"decisions": decisions, "after_answers": newest["version"] if newest else 0}
            await self._runner.put_artifact(
                run_id, "reopens.json", json.dumps(body), "approve_spec", self._artifact_key
            )
        except IntegrationError as err:
            raise to_application_error(err) from err
        return {"recorded": True}

    @activity.defn
    async def record_feedback(
        self, run_id: str, gate: str, text: str, size: str | None = None
    ) -> dict:
        """Stores what a person said at a gate as the next `feedback` version, for the session that reruns to read."""
        if not self._artifact_key:
            return {"skipped": "no artifact key"}
        body = {"gate": gate, "text": text, **({"size": size} if size else {})}
        try:
            await self._runner.put_artifact(
                run_id, "feedback.json", json.dumps(body), f"approve_{gate}", self._artifact_key
            )
        except IntegrationError as err:
            raise to_application_error(err) from err
        return {"recorded": True}

    @activity.defn
    async def preflight(
        self, run_id: str, job_id: str, ticket: dict, target: dict | None = None
    ) -> dict:
        """The lab host's own preflight check, run by the runner with no model. A failed check is a result, not a fault."""
        job = {
            "job_id": job_id,
            "run_id": run_id,
            "kind": "preflight",
            "repo": _repo("main", f"agent/{job_id}"[:100], target),
            "ticket": ticket,
            "plan_md": "",
            "limits": {"max_tokens": 1, "timeout_s": PREFLIGHT_TIMEOUT_S},
        }
        return await self._run_job(run_id, job_id, job)

    @activity.defn
    async def plan_session(
        self,
        run_id: str,
        job_id: str,
        ticket: dict,
        digest: dict,
        feedback: str | None,
        answers: list[dict] | None,
        allow_questions: bool,
        max_tokens: int,
        secret_handle: str,
        claude_model: str | None = None,
        target: dict | None = None,
        claude_effort: str | None = None,
    ) -> dict:
        """The `llm_plan` result, from a read-only Claude Code session on the repository instead of an n8n call."""
        base = digest["default_branch"]
        job = {
            "job_id": job_id,
            "run_id": run_id,
            "kind": "plan",
            # A plan job never pushes, so this branch only has to be a valid name.
            "repo": _repo(base, f"agent/{job_id}"[:100], target),
            "ticket": ticket,
            "plan_md": "",
            "digest": digest,
            "feedback": feedback,
            "answers": answers,
            "allow_questions": allow_questions,
            "secret_handle": secret_handle,
            "claude_model": claude_model,
            "claude_effort": claude_effort,
            "limits": {"max_tokens": max(max_tokens, 1), "timeout_s": self._harness_timeout_s},
        }
        result = await self._run_job(run_id, job_id, job)
        failure = result.get("failure") or {}
        if result.get("outcome") == "interrupted":
            if failure.get("reason") == "budget":
                return {"outcome": "budget", "usage": result["usage"], **_counts(result)}
            if result.get("blocked_until"):
                raise rate_limited(result["blocked_until"])
        if result.get("outcome") != "done" or not result.get("plan"):
            raise _session_failed(
                f"the plan session failed: {failure.get('message') or result.get('outcome')}",
                "PlanSessionFailed",
                result,
            )
        plan = {**result["plan"], "usage": result["usage"], **_counts(result)}
        if plan.get("outcome") == "plan":
            plan["confidence"] = confidence_score(plan.get("confidence"))
        return plan

    async def _settled(self, run_id: str, job_id: str, result: dict) -> dict:
        """The job's result with the gateway's count of its tokens in place of the harness's own, when the gateway has one."""
        if (used := await self._ledger(run_id, job_id)) is not None:
            # The ledger total covers every attempt of the job id, so the row already holds these attempts' tokens.
            result["attempts_usage"] = [
                {**a, "counted": True} for a in result.get("attempts_usage") or []
            ] or None
            result["usage"] = {
                **result.get("usage", {}),
                **self._ledger_usage(used, (result.get("usage") or {}).get("model")),
            }
        failure = result.get("failure") or {}
        if (
            result.get("outcome") == "interrupted"
            and failure.get("reason") == "rate_limit"
            and self._gateway is not None
        ):
            try:
                result["blocked_until"] = (await self._gateway.status()).get("blocked_until")
            except IntegrationError:
                pass
        return result

    @staticmethod
    def _checked(result: dict) -> dict:
        missing = [k for k in _RESULT_KEYS if k not in result]
        if missing:
            raise ApplicationError(
                f"agent runner result is missing: {', '.join(missing)}",
                type="InvalidIntegrationResponse",
                non_retryable=True,
            )
        return result

    @activity.defn
    async def open_mr(
        self, ticket_id: str, branch: str, title: str, body: str, target: dict | None = None
    ) -> dict:
        payload = {
            "ticket_id": ticket_id,
            "branch": branch,
            "title": title,
            "body": body,
            **_project(target),
        }
        return await self._call(self._codehost, "codehost-open-mr", payload, _MR_KEYS)

    @activity.defn
    async def get_mr(self, mr_id: str, target: dict | None = None) -> dict:
        """The merge request as the code host reports it now, with `ci` when the project has a pipeline."""
        return await self._call(
            self._codehost, "codehost-get-mr", {"mr_id": mr_id, **_project(target)}, ("state",)
        )

    @activity.defn
    async def comment_mr(
        self, mr_id: str, body: str, marker: str, target: dict | None = None
    ) -> dict:
        return await self._call(
            self._codehost,
            "codehost-comment-mr",
            {"mr_id": mr_id, "body": body, "marker": marker, **_project(target)},
            ("comment_id",),
        )

    @activity.defn
    async def comment_ticket(self, ticket_id: str, body: str, marker: str) -> dict:
        return await self._call(
            self._tracker,
            "tracker-comment",
            {"ticket_id": ticket_id, "body": body, "marker": marker},
            ("comment_id",),
        )

    @property
    def all(self) -> list:
        return [
            self.fetch_ticket,
            self.sync_tracker_status,
            self.revoke_secret,
            self.get_digest,
            self.llm_plan,
            self.prepare,
            self.investigate,
            self.shape,
            self.record_answers,
            self.auto_review,
            self.check_spec,
            self.save_spec,
            self.use_spec,
            self.record_feedback,
            self.record_reopens,
            self.record_run,
            self.preflight,
            self.baseline,
            self.plan_session,
            self.implement,
            self.open_mr,
            self.get_mr,
            self.comment_mr,
            self.comment_ticket,
        ]
