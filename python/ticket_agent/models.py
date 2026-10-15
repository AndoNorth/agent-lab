from dataclasses import dataclass, field
from enum import StrEnum


class RunState(StrEnum):
    RUNNING = "RUNNING"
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
    plan = "plan"
    approve_plan = "approve_plan"
    implement = "implement"
    open_mr = "open_mr"
    review_mr = "review_mr"
    comment = "comment"


# The actions `act` accepts in this slice; cancel, pause, resume and extend_budget come with the guardrails.
GATE_ACTIONS = ("approve_plan", "reject_plan", "approve_mr", "request_changes")


class StepStatus(StrEnum):
    pending = "pending"
    running = "running"
    retrying = "retrying"
    waiting = "waiting"
    done = "done"
    failed = "failed"


@dataclass
class RunInput:
    ticket_key: str
    preset: str


@dataclass
class TicketRef:
    key: str
    summary: str
    type: str
    priority: str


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


@dataclass
class RunView:
    run_id: str
    state: RunState
    budget: Budget
    ticket: TicketRef | None = None
    current_step: Step | None = None
    pause_requested: bool = False
    pause: dict | None = None
    steps: list[StepRow] = field(default_factory=list)
    gate: dict | None = None
    retry: dict | None = None
    result: dict | None = None
    error: dict | None = None
    rate: dict | None = None
    degraded: bool = False


@dataclass
class RunSummary:
    run_id: str
    ticket_key: str
    summary: str
    state: RunState
    current_step: Step | None
    spent_tokens: int
    total_tokens: int
    cost_usd: float
    started_at: str | None
    updated_at: str | None
