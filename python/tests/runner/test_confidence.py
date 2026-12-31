"""Auto mode's confidence (docs/system-design/speccing-session.md, "Auto mode"): derived from evidence and weighted by
score, never taken from the model's word. The expected values are worked out by hand from the scores."""

import pytest

from agent_runner.confidence import accept, cites_evidence, confidence, review
from agent_runner.spec import Option, Proposed, Ratings, SpecFactory
from agent_runner.spec import build as build_spec

FACTORY = SpecFactory(domains=["ticket-agent"], profile="backend", validation="unit tests")


def proposed(did: str, impact: int, undo: int, unc: int, reason: str, **kw) -> Proposed:
    return Proposed(
        id=did,
        title=f"Decision {did}",
        ratings=Ratings(impact=impact, undo_cost=undo, uncertainty=unc),
        options=[Option(id="a", label="A"), Option(id="b", label="B")],
        recommended="a",
        reason=reason,
        **kw,
    )


def spec(*items: Proposed):
    return build_spec(
        list(items),
        version=1,
        parent=None,
        template="decision-cards",
        destination="pipeline",
        summary="A change.",
        factory=FACTORY,
    )


@pytest.mark.parametrize(
    "reason, cites",
    [
        ("Matches python/ticket_agent/workflows.py:41", True),
        ("Reverses ADR-7, which we keep", True),
        ("The ticket SWF-12 asks for it", True),
        ("Tracked in #231", True),
        ("Seems like the nicer option", False),
        ("Most teams do it this way", False),
        ("Version 3.12 is current", False),
    ],
)
def test_a_reason_counts_as_evidence_only_when_it_names_a_source(reason, cites):
    decision = spec(proposed("d1", 1, 1, 2, reason)).decisions[0]
    assert cites_evidence(decision) is cites


def test_each_decision_counts_by_its_score_and_an_opinion_counts_zero():
    # d1 asks (score 40, cites a file line), d2 is an agent call (score 6, opinion only), d3 a fact (score 2).
    s = spec(
        proposed("d1", 5, 4, 4, "Matches src/app.py:3"),
        proposed("d2", 2, 1, 2, "Seems fine"),
        proposed("d3", 1, 1, 1, "", fact=True, answer="Python", citation="README.md:1"),
    )
    assert s.counts.asked == 1 and s.counts.agent == 1 and s.counts.fact == 1
    assert confidence(s, auto=True) == pytest.approx(42 / 48)
    # With a person at the gate the open ask decision has no answer, so it counts 0.
    assert confidence(s, auto=False) == pytest.approx(2 / 48)


def test_an_agent_answered_ask_decision_counts_by_its_evidence_and_a_person_answered_one_counts_one():
    s = spec(
        proposed("d1", 5, 4, 4, "Opinion only", answer="a", answered_by="person"),
        proposed("d2", 3, 3, 4, "Opinion only", answer="a", answered_by="agent"),
    )
    # d1 scores 40 and is a person's answer; d2 scores 21 and is the agent's opinion.
    assert confidence(s, auto=False) == pytest.approx(40 / 61)


def test_review_accepts_at_the_threshold_and_names_the_decisions_with_no_evidence():
    below = spec(
        proposed("d1", 5, 4, 4, "Matches src/app.py:3"),
        proposed("d2", 5, 4, 4, "Seems fine"),
    )
    result = review(below, 0.8)
    assert (result.confidence, result.accepted, result.gaps) == (0.5, False, ["d2"])
    assert review(below, 0.5).accepted is True


def test_accept_answers_every_waiting_ask_decision_with_its_recommendation_and_records_the_bar():
    s = spec(proposed("d1", 5, 4, 4, "Matches src/app.py:3", touches=True))
    result = review(s, 0.8)
    accepted = accept(s, result, turns=2, threshold=0.8)

    assert (accepted.version, accepted.parent) == (2, 1)
    d = accepted.decisions[0]
    assert (d.status, d.answer, d.answered_by) == ("closed", "a", "agent")
    assert accepted.auto.model_dump() == {"confidence": 1.0, "threshold": 0.8, "turns": 2}
    assert accepted.blocking() == []


def test_a_must_ask_decision_the_agent_closed_without_the_auto_block_is_refused():
    s = spec(proposed("d1", 5, 4, 4, "Matches src/app.py:3", touches=True))
    data = accept(s, review(s), turns=1).model_dump()
    data["auto"] = None
    with pytest.raises(ValueError, match="only in auto mode"):
        type(s).model_validate(data)
