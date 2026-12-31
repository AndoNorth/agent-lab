"""Auto mode's confidence in a spec: derived from the decisions' evidence, never from the model's own word.

Design: docs/system-design/speccing-session.md ("Auto mode"). Each decision counts by its score, so the calls that
matter weigh most, and it counts 1 when evidence settles it and 0 when it does not. Changing a rule here changes
when a run accepts its own spec, so it is a reviewed edit with the table in tests/runner/test_confidence.py.
"""

import re
from dataclasses import dataclass

from agent_runner.spec import AUTO_THRESHOLD, Auto, Decision, Spec

# What counts as a citation inside a reason: `path/file.ext:12`, an ADR, an intent entry or an issue or ticket id.
_EVIDENCE = re.compile(
    r"[\w./-]+\.\w+:\d+"
    r"|\bADR[- ]?\d+\b"
    r"|\bintent[- ]\w+"
    r"|(?<![\w/])#\d+\b"
    r"|\b[A-Z][A-Z0-9]+-\d+\b"
)


def cites_evidence(d: Decision) -> bool:
    """A decision cites evidence when it carries a citation or its reason names a file line, an ADR, an intent entry
    or a ticket. An opinion alone does not."""
    return bool((d.citation or "").strip()) or bool(_EVIDENCE.search(d.reason))


def settled(d: Decision, auto: bool) -> bool:
    """Whether evidence settles the decision, for the confidence."""
    if d.tier == "fact":
        return bool((d.citation or "").strip())
    if d.tier == "agent":
        return cites_evidence(d)
    if d.answered_by == "person":
        return True
    # An `ask` decision the agent answered counts by its evidence. In auto mode the agent answers every open or held
    # one with its recommendation, so those count the same way; with a person at the gate they count 0.
    if d.answered_by == "agent" or auto:
        return cites_evidence(d)
    return False


def confidence(spec: Spec, *, auto: bool = True) -> float:
    """The share of the spec's score that evidence settles, from 0 to 1."""
    total = sum(d.score for d in spec.decisions)
    if not total:
        return 1.0
    return sum(d.score for d in spec.decisions if settled(d, auto)) / total


@dataclass(frozen=True)
class Review:
    confidence: float
    accepted: bool
    gaps: list[str]


def review(spec: Spec, threshold: float = AUTO_THRESHOLD) -> Review:
    """One auto review: the confidence, whether it reaches the threshold, and the decisions whose reason cites nothing
    (what the next turn must fix)."""
    value = confidence(spec)
    gaps = [d.id for d in spec.decisions if not settled(d, True)]
    return Review(round(value, 4), value >= threshold, gaps)


def accept(spec: Spec, result: Review, turns: int, threshold: float = AUTO_THRESHOLD) -> Spec:
    """The next version, with every decision still waiting answered by the agent with its recommendation and the
    auto block recording why that was allowed."""
    decisions = []
    for d in spec.decisions:
        if d.tier == "ask" and d.status != "closed":
            d = d.model_copy(
                update={"status": "closed", "answer": d.recommended, "answered_by": "agent"}
            )
        decisions.append(d)
    return Spec.model_validate(
        spec.model_copy(
            update={
                "version": spec.version + 1,
                "parent": spec.version,
                "decisions": decisions,
                "auto": Auto(confidence=result.confidence, threshold=threshold, turns=turns),
            }
        ).model_dump()
    )
