import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

import targets

# A job id is a directory name and a branch is a git ref, so both are held to a strict alphabet.
_JOB_ID = re.compile(r"[A-Za-z0-9._-]{1,128}")
_BRANCH = re.compile(r"agent/[A-Za-z0-9._-]{1,100}")
_BASE = re.compile(r"[A-Za-z0-9._/-]{1,100}")

Outcome = Literal["done", "needs_input", "failed", "interrupted"]
FailureReason = Literal[
    "no_changes", "timeout", "budget", "rate_limit", "git_failed", "harness_error"
]


class Repo(BaseModel):
    base: str
    branch: str
    # The registry id and the working directory the run was started with. Neither carries a URL.
    target: str | None = None
    workdir: str = ""

    @field_validator("base")
    @classmethod
    def _base(cls, value: str) -> str:
        if not _BASE.fullmatch(value) or value.startswith("-") or ".." in value:
            raise ValueError("invalid base branch")
        return value

    @field_validator("target")
    @classmethod
    def _target(cls, value: str | None) -> str | None:
        if value is not None and not targets.TARGET_ID.fullmatch(value):
            raise ValueError("invalid target")
        return value

    @field_validator("workdir")
    @classmethod
    def _workdir(cls, value: str) -> str:
        try:
            return targets.check_workdir(value)
        except targets.TargetError as err:
            raise ValueError("invalid workdir") from err

    @field_validator("branch")
    @classmethod
    def _branch(cls, value: str) -> str:
        if not _BRANCH.fullmatch(value) or ".." in value or value.endswith((".lock", ".")):
            raise ValueError("branch must look like agent/<ticket_id>-<suffix>")
        return value


class Limits(BaseModel):
    max_tokens: int = Field(gt=0)
    timeout_s: float = Field(gt=0)


class JobRequest(BaseModel):
    job_id: str
    run_id: str
    repo: Repo
    ticket: dict
    plan_md: str
    feedback: str | None = None
    answers: list[dict] | None = None
    allow_questions: bool = False
    limits: Limits
    # A handle to a per-run Claude token held by the wrapper, redeemed once by the runner. Never the token itself.
    secret_handle: str | None = None
    claude_model: str | None = None
    claude_effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    # A plan job reads the checkout and answers with a plan, and publishes nothing.
    # A preflight job runs the workspace's own preflight script on the lab host, with no model and no checkout.
    # A baseline job runs the target's verify commands at `base_sha` with no model and stores `baseline.json`.
    # An investigate job is read only like a plan job: it works from `base_sha`, answers with `investigation.md`, and the
    # runner stores that as a session artifact of the run.
    kind: Literal["implement", "plan", "preflight", "investigate", "shape", "baseline"] = (
        "implement"
    )
    digest: dict | None = None
    base_sha: str | None = Field(default=None, pattern=r"^[0-9a-f]{7,64}$")
    # A shape job after the spec gate sent the spec back: revise the spec and open no new decisions.
    revise: bool = False
    # The spec template a shape job follows. The wrapper validates the choice; the runner accepts only the ids it has prompts for.
    spec_template: Literal["decision-cards", "superpowers"] | None = None
    # Where the spec this shape job writes goes. A spec-only run ends at the approved spec; None is a pipeline's spec.
    spec_destination: Literal["pipeline", "spec-only"] | None = None

    @field_validator("job_id")
    @classmethod
    def _job_id(cls, value: str) -> str:
        if not _JOB_ID.fullmatch(value) or value in (".", ".."):
            raise ValueError("invalid job_id")
        return value


class Usage(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    # Prompt tokens the provider served from its cache or wrote to it. They are outside `input_tokens`, and they are
    # real work for a budget and for reading how a run went.
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    requests: int = 0
    model: str = ""
    # The reasoning effort the job ran with, empty when the model's default applied.
    effort: str = ""


class Failure(BaseModel):
    reason: FailureReason
    message: str


class FileChange(BaseModel):
    path: str
    additions: int
    deletions: int


class JobResult(BaseModel):
    outcome: Outcome
    summary: str = ""
    questions: list[dict] | None = None
    failure: Failure | None = None
    usage: Usage = Field(default_factory=Usage)
    cost_usd: float | None = None
    log_tail: str = ""
    branch: str
    commit_sha: str | None = None
    commit_count: int = 0
    files_changed: list[FileChange] = Field(default_factory=list)
    # What the run page shows about the step without fetching the trace: model round trips and tool calls.
    turns: int = 0
    tool_calls: int = 0
    # Tool use by tool, refusals by rule, skills, agents and scripts: see `agent_runner.trace.ToolUse`. Counted as events arrive, so it holds past the trace's entry cap.
    tool_use: dict | None = None
    # The AI workspace build the job ran in: layer, source commit and inventory. Absent when the harness has no workspace.
    workspace: dict | None = None
    # The first few refusals of each rule the job's sessions met, as {rule, input, message}. The worker stores them as
    # the run's workspace events and keeps them off the result it hands the workflow.
    refusal_examples: list[dict] | None = None
    # A plan job's parsed reply, see `agent_runner.plan_prompt.parse_plan_reply`.
    plan: dict | None = None
    # The artifact an investigate job stored: name, version and sha256, never the content.
    artifact: dict | None = None
    # Every artifact the job stored, in order, each as name, version, sha256 and a small head the workflow can use.
    artifacts: list[dict] = Field(default_factory=list)
    # The earlier attempts of this job id that were lost before this one, each {attempt, tokens, error}. See `JobState.attempts`.
    attempts_usage: list[dict] | None = None


class JobState(BaseModel):
    """What `GET /jobs/{id}` returns, and what is kept on the volume."""

    state: Literal["queued", "running", "done", "lost", "cancelled"]
    progress: dict | None = None
    result: JobResult | None = None
    updated_at: float = 0.0
    # Each attempt of this job id that was lost, in order: {attempt, tokens, error}. A retry starts the same job id again and wipes
    # the lost attempt's work, so its tokens (the last progress it reported) and its error are kept here.
    attempts: list[dict] = Field(default_factory=list)


class ArtifactWrite(BaseModel):
    """The engine's write of an artifact: the content, the step that produced it and the job it relates to."""

    content: str
    step: str = Field(min_length=1, max_length=64)
    job_id: str = Field(default="", max_length=128)


class PrepareRequest(BaseModel):
    """Pin the commit a run starts from. `max_age_h` is how old the mirror sync may be."""

    run_id: str = Field(pattern=r"^[A-Za-z0-9._-]{1,128}$")
    target: str = Field(min_length=1, max_length=80)
    max_age_h: float = Field(default=24.0, gt=0, le=24 * 365)
