"""Decision triage: the shaper's rated `decisions.json` becomes `spec.json` and the decisions view a person answers.

Design: docs/system-design/speccing-session.md ("Ratings and the cut"). The shaper reports ratings and marks; the
engine scores, ranks and tiers them with `spec.cut`, so the prompt never decides what a person is asked.
"""

from agent_runner.artifacts import Decision as Card
from agent_runner.artifacts import Decisions, Option, front_matter
from agent_runner.spec import (
    Figure,
    Proposed,
    Spec,
    SpecFactory,
    build,
)
from agent_runner.spec import Option as SpecOption


class TriageError(ValueError):
    """The shaper's decisions cannot be triaged; the message tells it what to fix."""


def is_rated(decisions: Decisions) -> bool:
    return any(d.ratings for d in decisions.decisions)


def _proposed(card: Card, answered_by: dict[str, str]) -> Proposed:
    who = answered_by.get(card.id)
    closed = card.status == "closed" and card.answer is not None
    return Proposed(
        id=card.id,
        title=card.title,
        fact=card.fact,
        ratings=card.ratings,
        options=[SpecOption(id=o.id, label=o.label, tradeoffs=o.tradeoff) for o in card.options],
        recommended=card.recommended,
        reason=card.reason or card.why,
        answer=card.answer if closed and (card.fact or who) else None,
        answered_by=who if closed and not card.fact else None,
        citation=card.citation,
        reverses=card.reverses,
        touches=card.touches,
        ticket_asks=card.ticket_asks,
        approaches=card.approaches,
        reopens=card.reopens,
    )


def triage(
    decisions: Decisions,
    spec_md: str,
    *,
    answered_by: dict[str, str],
    prior: Spec | None,
    figures: list[Figure] | None = None,
) -> tuple[Spec, Decisions]:
    """The spec of this round and the decisions view that matches it.

    `answered_by` maps each decision a person or the agent answered to who did. The spec's summary is the shaper's
    spec body, so the rendering `implement` reads keeps the prose as well as the decisions."""
    missing = [d.id for d in decisions.decisions if d.ratings is None]
    if missing:
        raise TriageError(
            "give every decision ratings (impact, undo_cost, uncertainty from 1 to 5); missing on "
            + ", ".join(missing)
        )
    for d in decisions.decisions:
        if d.fact and not (d.citation or "").strip():
            raise TriageError(f"decision {d.id} is a fact, so it needs a citation")
    head, body = front_matter(spec_md)
    try:
        spec = build(
            [_proposed(d, answered_by) for d in decisions.decisions],
            version=prior.version + 1 if prior else 1,
            parent=prior.version if prior else None,
            template=prior.template if prior else "decision-cards",
            destination=prior.destination if prior else "pipeline",
            summary=body,
            factory=SpecFactory.model_validate(head["factory"]),
            figures=figures if figures is not None else (prior.figures if prior else []),
        )
    except ValueError as err:
        raise TriageError(str(err)) from err
    return spec, view(decisions, spec)


def view(decisions: Decisions, spec: Spec) -> Decisions:
    """`decisions.json` as the engine settles it: status, tier, ratings, score and rank from the spec, the shaper's
    wording and visuals kept."""
    shaped = {d.id: d for d in decisions.decisions}
    cards = []
    for d in spec.decisions:
        card = shaped[d.id]
        cards.append(
            card.model_copy(
                update={
                    "status": d.status,
                    "answer": d.answer,
                    "tier": d.tier,
                    "score": d.score,
                    "rank": d.rank,
                    "reason": d.reason or card.reason,
                    "options": [
                        Option(id=o.id, label=o.label, tradeoff=o.tradeoffs) for o in d.options
                    ]
                    or card.options,
                }
            )
        )
    return decisions.model_copy(update={"decisions": cards})


def settled_ids(spec: Spec | None) -> set[str]:
    """The decisions the engine itself closed (agent calls and facts), which the shaper may keep closed."""
    return {d.id for d in spec.decisions if d.tier in ("agent", "fact")} if spec else set()
