"""Which loop a step row starts: the rule that names a rerun by the row before it.

A loop is work sent back to a step that ran already. The rows of a run are in order, so a row is a loop when it runs a
working step again after a gate, a question round or a CI check, or any step again right after its own failed row, and
the row before it names the kind. One rule covers every kind, so a pipeline that adds a gate adds no code here. The
kinds, their ceilings and what each points to are in docs/system-design/metrics.md, "Loops and tools per project
workspace".
"""

import re

# The steps that do the model's work. A gate or a CI watch that repeats inside a loop belongs to that loop.
WORKING_STEPS = ("investigate", "shape", "plan", "implement")

# The row before a rerun of a working step, and the kind it names.
AFTER_ROW = {
    "approve_plan": "plan_send_back",
    "review_mr": "mr_send_back",
    "approve_investigation": "investigation_rework",
    "approve_spec": "spec_revision",
    "answer": "question_round",
    "answer_decisions": "decision_round",
    "watch_ci": "ci_fix",
}
# A failed row run again: stopped by the allowance or the shared limit, or restarted for any other error.
STOP_ERROR = re.compile(r"^Stopped: budget|token allowance is spent|shared inference limit")
KINDS = (*AFTER_ROW.values(), "retry", "budget_stop", "restart")

# The gate whose send-back names each kind, for the send-back rate per gate.
GATE_OF = {
    "plan_send_back": "approve_plan",
    "mr_send_back": "review_mr",
    "investigation_rework": "approve_investigation",
    "spec_revision": "approve_spec",
}

# Reruns the workflow allows before it stops asking (MAX_INVESTIGATION_REWORKS, MAX_SPEC_REVISIONS,
# MAX_QUESTION_ROUNDS per phase, MAX_DECISION_ROUNDS). The others have no ceiling, or one the run record says.
CEILINGS = {
    "investigation_rework": 3,
    "spec_revision": 3,
    "question_round": 2,
    "decision_round": 3,
}

POINTS_TO = {
    "plan_send_back": "The plan step's agent file and the repo card's context. Repeated send-backs: a pipeline with investigate or shape before plan",
    "mr_send_back": "The implement step's agent file, the target's verify commands, the repo card's conventions",
    "investigation_rework": ".claude/agents/investigator.md",
    "spec_revision": ".claude/agents/shaper.md",
    "question_round": "The repo card and AGENTS.append.md: an answer given in two runs is a fact the workspace should hold",
    "decision_round": "The repo card, when a decision gets the same answer in two runs; .claude/agents/shaper.md, when answers often leave its recommendation",
    "ci_fix": "The failing check in the target's verify list in the layer's targets.yaml, and .claude/platform-preflight.sh when the check failed for a missing tool",
    "retry": "Factory operations: the runner, the dispatch host and the code host connection a failed attempt hit",
    "budget_stop": "Factory operations: the run's allowance and the shared inference limit (SFCT_INFERENCE_TPM_LIMIT)",
    "restart": "Factory operations, by the failed step's error",
}


def classify_rows(rows: list[dict]) -> list[str | None]:
    """The loop kind each row starts, None for a row that starts none. `retry` is not a row kind: an attempt is not a row."""
    kinds: list[str | None] = []
    for i, row in enumerate(rows):
        prev = rows[i - 1] if i else None
        kind = None
        if prev is not None:
            if prev.get("step") == row.get("step") and prev.get("status") == "failed":
                kind = (
                    "budget_stop" if STOP_ERROR.search(prev.get("last_error") or "") else "restart"
                )
            elif row.get("step") in WORKING_STEPS and int(row.get("iteration") or 1) > 1:
                kind = AFTER_ROW.get(str(prev.get("step")))
        kinds.append(kind)
    return kinds
