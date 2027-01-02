from dataclasses import dataclass, field
from enum import StrEnum


class RunState(StrEnum):
    RUNNING = "RUNNING"
    AWAITING_ANSWER = "AWAITING_ANSWER"
    AWAITING_INVESTIGATION_APPROVAL = "AWAITING_INVESTIGATION_APPROVAL"
    AWAITING_DECISIONS = "AWAITING_DECISIONS"
    AWAITING_SPEC_APPROVAL = "AWAITING_SPEC_APPROVAL"
    AWAITING_PLAN_APPROVAL = "AWAITING_PLAN_APPROVAL"
    AWAITING_MR_REVIEW = "AWAITING_MR_REVIEW"
    PAUSED = "PAUSED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    COMPLETED = "COMPLETED"
    UNKNOWN = "UNKNOWN"


class Step(StrEnum):
    fetch_ticket = "fetch_ticket"
    preflight = "preflight"
    prepare = "prepare"
    baseline = "baseline"
    investigate = "investigate"
    approve_investigation = "approve_investigation"
    shape = "shape"
    answer_decisions = "answer_decisions"
    approve_spec = "approve_spec"
    plan = "plan"
    answer = "answer"
    approve_plan = "approve_plan"
    implement = "implement"
    open_mr = "open_mr"
    watch_ci = "watch_ci"
    review_mr = "review_mr"
    comment = "comment"


# Every action `act` accepts. Which of them applies depends on the state the run is in.
ACTIONS = (
    "answer",
    "approve_investigation",
    "answer_decisions",
    "approve_spec",
    "approve_plan",
    "reject_plan",
    "approve_mr",
    "request_changes",
    "reopen_decisions",
    "extend_budget",
    "pause",
    "resume",
    "restart",
    "cancel",
)


class StepStatus(StrEnum):
    pending = "pending"
    running = "running"
    retrying = "retrying"
    waiting = "waiting"
    done = "done"
    failed = "failed"
    skipped = "skipped"


# The id every later call uses: a GitHub issue number, a JIRA key, or a todo item id.
TICKET_ID = r"[A-Za-z0-9._-]{1,64}"


@dataclass
class RunInput:
    ticket_id: str
    preset: str
    # The runner's wall clock for the harness. The `implement` activity's own timeout is this plus the clone and push.
    harness_timeout_s: int = 900
    # Below this many tokens left in a phase the run stops at Budget exceeded instead of making a call.
    min_llm_tokens: int = 500
    # A handle to a per-run Claude token held in the wrapper, never the token itself.
    secret_handle: str | None = None
    claude_model: str | None = None
    # The resolved run target: {id, project, workdir}. None means the stack's default repo, as before targets existed.
    target: dict | None = None
    # low, medium, high, xhigh or max for every Claude Code step of the run. None keeps the model's default.
    claude_effort: str | None = None
    # A label for who the run is for, shown on the run and beside its token usage. It is not an identity: nothing authenticates it.
    owner: str | None = None
    # The resolved pipeline: {id, name, steps}. None means the built-in flow.
    pipeline: dict | None = None
    # CI watch after the merge request opens. Zero seconds of waiting turns the step off, which is the default.
    ci_poll_s: int = 30
    ci_wait_s: int = 0
    ci_fix_attempts: int = 2
    # Check the lab host before the plan. Set only for a deployment whose harness has a host to check.
    preflight: bool = False
    # Pin the commit the run works from, read from the repo mirror. Set when the run's pipeline lists `prepare`.
    prepare: bool = False
    # Run the target's verify commands on the pinned commit before any model step. Set when the pipeline lists `baseline`.
    baseline: bool = False
    # Investigate the ticket and stop for a person to approve the findings, before the plan. Set when the pipeline lists it.
    investigate: bool = False
    # Shape the ticket into decisions and a spec, with rounds of answers and a gate on the spec. Set when the pipeline lists it.
    shape: bool = False
    # Auto mode of the speccing session: with no person at the spec gate the agent may accept the spec itself once the
    # engine's confidence in it reaches the threshold. Chosen at Start.
    auto_spec: bool = False
    # The spec-only run whose saved spec this run starts from, so it skips shaping and its plan. Set at start from the
    # newest spec-only run of the ticket that saved one.
    spec_from: str | None = None
    mirror_max_age_h: float = 24.0
    # How the merge request title and body start are written, from the target's mr block, or the default target's when
    # the run names none. Kept apart from `target` so a run with no target still reaches the stack's default repo.
    mr_format: dict | None = None


@dataclass
class StepRow:
    step: Step
    iteration: int = 1
    status: StepStatus = StepStatus.pending
    attempts: int = 0
    started_at: str | None = None
    duration_ms: int | None = None
    tokens: int = 0
    cost_usd: float = 0.0
    last_error: str | None = None
    feedback: str | None = None
    # What the run page shows about the step: {model, input_tokens, output_tokens} and, for a harness job,
    # {job_id, turns, tool_calls}. The full tool-call trace stays on the runner and is fetched by job_id.
    detail: dict | None = None
    answers: list[dict] | None = None  # the {question, answer} pairs that caused this iteration
    # The `agent:` the run's pipeline names for this step, empty when it names none.
    agent: str = ""


@dataclass
class PhaseBudget:
    allowance: int
    spent: int = 0


@dataclass
class Budget:
    preset: str
    total_tokens: int
    phases: dict[str, PhaseBudget]
    spent_tokens: int = 0
    cost_usd: float = 0.0
    # How many cache-read tokens count as one against the allowances. A view without it is from a run that counted them
    # in full.
    cache_reads_per_token: int = 1


@dataclass
class RunView:
    run_id: str
    state: RunState
    budget: Budget
    ticket: dict | None = (
        None  # the neutral TicketSummary: the ticket without body and acceptance criteria
    )
    current_step: Step | None = None
    pause_requested: bool = False
    pause: dict | None = None
    steps: list[StepRow] = field(default_factory=list)
    gate: dict | None = None
    retry: dict | None = None
    mr: dict | None = None  # {id, url, branch, commits}
    result: dict | None = None
    error: dict | None = None
    warnings: list[dict] = field(default_factory=list)  # {kind: "tracker_sync", message}
    # Tracker writes a read-only tracker answered with the read-only result: {kind: "tracker_status" | "tracker_comment", message}
    skipped: list[dict] = field(default_factory=list)
    rate: dict | None = None
    degraded: bool = False
    # True when the run was started with a per-run Claude token. The token itself is never kept on the view.
    own_claude_token: bool = False
    owner: str | None = None
    # The pipeline the run started with, as {id, name, steps}. None means the built-in flow.
    pipeline: dict | None = None


@dataclass
class RunSummary:
    run_id: str
    ticket_id: str
    ticket_key: str  # Ticket.key, the display string
    title: str
    state: RunState
    current_step: Step | None
    # None when the worker is offline and the run cannot be read.
    spent_tokens: int | None
    total_tokens: int | None
    cost_usd: float | None
    started_at: str | None
    updated_at: str | None
    # The current step row's started_at: the run's own `updated_at` is its start time while it is open, so
    # this is what says how long a run has sat at a step or gate. None when no step row has started yet.
    step_started_at: str | None = None


# The neutral TicketStatus vocabulary a tracker maps to its own mechanism.
TICKET_STATUSES = ("ready", "running", "needs-input", "in-review", "done", "failed")
