"""The spec contract of the interactive speccing session: `spec.json`, the engine's cut and the `spec.md` rendered from it.

Design: docs/system-design/speccing-session.md. The shaper proposes decisions with ratings and marks; the engine, never
the prompt, scores them, ranks them and sets each one's tier and status. `implement` reads the same file.
"""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

ASK_CAP = 10
ASK_FLOOR = 12
# Auto mode: the least confidence at which the agent may accept the spec, and the review turns it gets to reach it.
AUTO_THRESHOLD = 0.8
AUTO_TURNS = 3
MARKS = ("reverses", "touches", "ticket_asks", "approaches")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Option(_Strict):
    id: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1)
    tradeoffs: str = ""


class Ratings(_Strict):
    impact: int = Field(ge=1, le=5)
    undo_cost: int = Field(ge=1, le=5)
    uncertainty: int = Field(ge=1, le=5)

    @property
    def score(self) -> int:
        return self.impact * (self.undo_cost + self.uncertainty)


class Decision(_Strict):
    id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1)
    tier: Literal["ask", "agent", "fact"]
    status: Literal["open", "held", "closed"]
    ratings: Ratings
    score: int = Field(ge=2, le=50)
    rank: int | None = Field(default=None, ge=1)
    options: list[Option] = []
    recommended: str | None = None
    reason: str = ""
    answer: str | None = None
    answered_by: Literal["person", "agent"] | None = None
    citation: str | None = None
    reverses: bool = False
    touches: bool = False
    ticket_asks: bool = False
    approaches: bool = False
    reopens: int = Field(default=0, ge=0)

    @property
    def must_ask(self) -> bool:
        return self.reverses or self.touches or self.ticket_asks or self.approaches

    @model_validator(mode="after")
    def _rules(self) -> "Decision":
        who = f"decision {self.id}"
        if self.score != self.ratings.score:
            raise ValueError(
                f"{who}: score must be impact x (undo cost + uncertainty), {self.ratings.score}"
            )
        if self.tier == "fact":
            if not (self.citation or "").strip():
                raise ValueError(f"{who}: a fact needs a citation")
            if self.status != "closed" or not self.answer:
                raise ValueError(f"{who}: a fact is closed with its answer")
            return self
        if len(self.options) < 2:
            raise ValueError(f"{who}: needs at least two options")
        if self.recommended not in {o.id for o in self.options}:
            raise ValueError(f"{who}: needs a recommendation that is one of its options")
        if not self.reason.strip():
            raise ValueError(f"{who}: needs a reason")
        if self.rank is None:
            raise ValueError(f"{who}: needs a rank")
        if self.tier == "agent":
            if self.must_ask:
                raise ValueError(f"{who}: carries a must-ask mark, so the agent may not decide it")
            if self.status != "closed" or self.answer != self.recommended:
                raise ValueError(
                    f"{who}: an agent call is closed with its recommendation as the answer"
                )
            if self.answered_by not in (None, "agent"):
                raise ValueError(f"{who}: an agent call is answered by the agent")
        elif self.status == "closed":
            if not self.answer or self.answered_by is None:
                raise ValueError(f"{who}: a closed ask decision needs its answer and who gave it")
        elif self.answer is not None:
            raise ValueError(f"{who}: an unanswered decision has no answer")
        if self.status == "held" and self.tier != "ask":
            raise ValueError(f"{who}: only an ask decision can be held")
        return self


class Figure(_Strict):
    id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    source: str = Field(min_length=1)
    image: str = Field(min_length=1)
    # Set by the engine when this version's source differs from the parent's, so a reader sees what was redrawn.
    changed: bool = False


class SpecFactory(_Strict):
    domains: list[str] = Field(min_length=1)
    profile: Literal["backend", "full-stack", "docs"]
    hot_reload: bool = False
    needs: list[str] = []
    sensitivity: str = "normal"
    validation: str = Field(min_length=1)


class Counts(_Strict):
    asked: int = Field(ge=0)
    agent: int = Field(ge=0)
    fact: int = Field(ge=0)
    reopened: int = Field(ge=0)


def counts_of(decisions: list[Decision]) -> Counts:
    return Counts(
        asked=sum(d.tier == "ask" for d in decisions),
        agent=sum(d.tier == "agent" for d in decisions),
        fact=sum(d.tier == "fact" for d in decisions),
        reopened=sum(d.reopens > 0 for d in decisions),
    )


class Auto(_Strict):
    """What let the agent accept the spec itself: the confidence the engine derived, the bar and the turns used."""

    confidence: float = Field(ge=0, le=1)
    threshold: float = Field(ge=0, le=1)
    turns: int = Field(ge=0)


class Spec(_Strict):
    version: int = Field(ge=1)
    parent: int | None = Field(default=None, ge=1)
    template: Literal["decision-cards", "superpowers"]
    destination: Literal["pipeline", "spec-only"]
    summary: str = Field(min_length=1)
    figures: list[Figure] = []
    decisions: list[Decision]
    requirements: list[str] = []
    scope: list[str] = []
    factory: SpecFactory
    counts: Counts
    auto: Auto | None = None

    @model_validator(mode="after")
    def _rules(self) -> "Spec":
        if (self.parent is None) != (self.version == 1):
            raise ValueError("version 1 has no parent and every later version names one")
        if self.parent is not None and self.parent >= self.version:
            raise ValueError("parent must be an earlier version")
        for what, items in (
            ("decision", [d.id for d in self.decisions]),
            ("figure", [f.id for f in self.figures]),
        ):
            if len(items) != len(set(items)):
                raise ValueError(f"{what} ids must be unique")
        if sum(d.tier == "ask" and d.status == "open" for d in self.decisions) > ASK_CAP:
            raise ValueError(f"at most {ASK_CAP} ask decisions may be open")
        if self.counts != counts_of(self.decisions):
            raise ValueError("counts do not match the decisions")
        for d in self.decisions:
            if d.must_ask and d.status == "closed" and d.answered_by == "agent":
                if self.auto is None or self.auto.confidence < self.auto.threshold:
                    raise ValueError(
                        f"decision {d.id}: a must-ask decision is closed by the agent only in auto mode, "
                        "with the spec's confidence at or above the threshold"
                    )
        return self

    def blocking(self) -> list[str]:
        """The must-ask decisions that are still open or held, which refuse the spec's approval."""
        return [d.id for d in self.decisions if d.must_ask and d.status != "closed"]


class Proposed(_Strict):
    """A decision as the shaper writes it, before the engine scores it and sets its tier."""

    id: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1)
    fact: bool = False
    ratings: Ratings
    options: list[Option] = []
    recommended: str | None = None
    reason: str = ""
    answer: str | None = None
    answered_by: Literal["person", "agent"] | None = None
    citation: str | None = None
    reverses: bool = False
    touches: bool = False
    ticket_asks: bool = False
    approaches: bool = False
    reopens: int = Field(default=0, ge=0)
    # A person reopened it and has not answered since, so it is asked again whatever its score. Unlike a must-ask mark
    # it never blocks approval: the person may reopen a call and then approve without answering.
    reopened: bool = False

    @property
    def must_ask(self) -> bool:
        return self.reverses or self.touches or self.ticket_asks or self.approaches


def _natural(text: str) -> list:
    return [int(p) if p.isdigit() else p for p in re.split(r"(\d+)", text)]


def cut(
    proposed: list[Proposed], ask_cap: int = ASK_CAP, ask_floor: int = ASK_FLOOR
) -> list[Decision]:
    """Scores, ranks and tiers the shaper's decisions.

    Facts sit outside the cut. A decision someone already answered (a person, or the agent in auto mode) stays `ask`
    and closed. The rest are ordered with
    the must-ask decisions first (`approaches` ahead of the other marks), then by score, ties by id; those must-ask or
    at or above `ask_floor` take the open places up to `ask_cap`, the ones that qualify but do not fit are `held`, and
    every other decision is an `agent` call that takes its recommendation."""
    ask_cap = min(ask_cap, ASK_CAP)
    out: dict[str, Decision] = {}
    rest: list[Proposed] = []
    for p in proposed:
        base = {
            "id": p.id,
            "title": p.title,
            "ratings": p.ratings,
            "score": p.ratings.score,
            "reverses": p.reverses,
            "touches": p.touches,
            "ticket_asks": p.ticket_asks,
            "approaches": p.approaches,
            "reopens": p.reopens,
        }
        if p.fact:
            out[p.id] = Decision(
                **base, tier="fact", status="closed", answer=p.answer, citation=p.citation
            )
        else:
            rest.append(p)
    rest.sort(
        key=lambda p: (
            not p.approaches,
            not (p.must_ask or p.reopened),
            -p.ratings.score,
            _natural(p.id),
        )
    )
    free = ask_cap
    for rank, p in enumerate(rest, start=1):
        shared = {
            "id": p.id,
            "title": p.title,
            "ratings": p.ratings,
            "score": p.ratings.score,
            "rank": rank,
            "options": p.options,
            "recommended": p.recommended,
            "reason": p.reason,
            "reverses": p.reverses,
            "touches": p.touches,
            "ticket_asks": p.ticket_asks,
            "approaches": p.approaches,
            "reopens": p.reopens,
        }
        if p.answer is not None and p.answered_by is not None and not p.reopened:
            out[p.id] = Decision(
                **shared, tier="ask", status="closed", answer=p.answer, answered_by=p.answered_by
            )
        elif p.must_ask or p.reopened or p.ratings.score >= ask_floor:
            status = "open" if free > 0 else "held"
            free -= status == "open"
            out[p.id] = Decision(**shared, tier="ask", status=status)
        else:
            out[p.id] = Decision(
                **shared, tier="agent", status="closed", answer=p.recommended, answered_by="agent"
            )
    return [out[p.id] for p in proposed]


def build(
    proposed: list[Proposed],
    *,
    version: int,
    parent: int | None,
    template: Literal["decision-cards", "superpowers"],
    destination: Literal["pipeline", "spec-only"],
    summary: str,
    factory: SpecFactory,
    figures: list[Figure] | None = None,
    requirements: list[str] | None = None,
    scope: list[str] | None = None,
    ask_cap: int = ASK_CAP,
    ask_floor: int = ASK_FLOOR,
    auto: Auto | None = None,
) -> Spec:
    """The spec of one round: the cut applied, the counts written by the engine."""
    decisions = cut(proposed, ask_cap, ask_floor)
    return Spec(
        version=version,
        parent=parent,
        template=template,
        destination=destination,
        summary=summary,
        figures=figures or [],
        decisions=decisions,
        requirements=requirements or [],
        scope=scope or [],
        factory=factory,
        counts=counts_of(decisions),
        auto=auto,
    )


def check_spec_json(content: str) -> Spec:
    """The parsed spec, or ValueError (pydantic's ValidationError is one) naming what the contract refuses."""
    return Spec.model_validate(json.loads(content))


def render_md(spec: Spec) -> str:
    """The `spec.md` of a spec: the `factory` front matter `implement` reads, then the summary, the decisions that
    were settled, the requirements and the scope. Rendered from the json so the two never drift."""
    factory = spec.factory.model_dump()
    lines = ["---", "factory:"]
    lines += [f"  {k}: {json.dumps(v)}" for k, v in factory.items()]
    lines += ["---", "", "## Summary", "", spec.summary]
    settled = [
        d for d in sorted(spec.decisions, key=lambda d: d.rank or 99) if d.status == "closed"
    ]
    if settled:
        lines += ["", "## Decisions"]
        for d in settled:
            by = d.citation if d.tier == "fact" else f"{d.answered_by}: {d.reason}"
            lines += ["", f"- **{d.title}**: {_answer_label(d)} ({d.tier}, {by})"]
    for title, items in (("Requirements", spec.requirements), ("Scope", spec.scope)):
        if items:
            lines += ["", f"## {title}", ""] + [f"- {i}" for i in items]
    if spec.figures:
        lines += ["", "## Figures", ""] + [f"- {f.title}: `{f.image}`" for f in spec.figures]
    return "\n".join(lines) + "\n"


def _answer_label(d: Decision) -> str:
    for o in d.options:
        if o.id == d.answer:
            return o.label
    return d.answer or ""
