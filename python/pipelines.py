"""Run pipelines declared as data: an ordered list of steps, each naming a step type from a registry.

Pipelines come from reviewed files in the AI workspace (`pipelines/*.yaml`), never from a request. A file that is
not valid is refused at load, so a bad edit is found before a run starts.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ruamel.yaml import YAML

PIPELINE_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
ON_FAIL = ("fail", "feedback")
# The settings every step may carry, then the ones a type adds. Anything else is refused.
COMMON = {"type", "agent", "may_ask"}
# Step type -> the extra settings it accepts, and the ones it requires.
STEP_TYPES: dict[str, tuple[set[str], set[str]]] = {
    "fetch_ticket": (set(), set()),
    # Runs only for a harness that dispatches to a lab host, so it is not part of the built-in flow below.
    "preflight": (set(), set()),
    # Pins the commit the run works from. It may sit right after fetch_ticket, and the built-in flow does not need it.
    "prepare": (set(), set()),
    # Runs the target's verify commands on the pinned commit before any model step. It follows prepare and needs no model.
    "baseline": (set(), set()),
    # A read only session that reports findings, and the gate where a person approves them. Neither is in the built-in flow.
    "investigate": (set(), set()),
    "approve_investigation": (set(), set()),
    # Decisions for a person to answer in rounds, and a spec to approve. None is in the built-in flow.
    "shape": (set(), set()),
    "answer_decisions": (set(), set()),
    "approve_spec": (set(), set()),
    "plan": (set(), set()),
    "approve_plan": (set(), set()),
    "implement": (set(), set()),
    "validate": ({"commands", "on_fail"}, {"commands"}),
    "open_mr": (set(), set()),
    "review_mr": (set(), set()),
    # Runs only when the CI watch is on (SFCT_CI_WAIT_S above 0), so it is not part of the built-in flow below.
    "watch_ci": (set(), set()),
    "comment": (set(), set()),
}


# The step order the workflow runs today. A pipeline is runnable only while it lists exactly these steps.
BUILT_IN_FLOW = (
    "fetch_ticket",
    "plan",
    "approve_plan",
    "implement",
    "open_mr",
    "review_mr",
    "comment",
)
SHAPED_FLOW = tuple(s for s in BUILT_IN_FLOW if s not in ("plan", "approve_plan"))
# A spec-only run ends at the approved spec: it reads the ticket and shapes it, and writes no code.
SPEC_ONLY_FLOW = ("fetch_ticket",)


# Steps a pipeline may add to the built-in flow, because the workflow runs them from a flag on the run.
OPTIONAL_STEPS = {
    "prepare",
    "baseline",
    "investigate",
    "approve_investigation",
    "shape",
    "answer_decisions",
    "approve_spec",
}


# The spec templates a shaping pipeline may name. Both write the same `spec.json`, so only the shaping session reads the
# template, and the steps after it never branch on it. The first is the default.
SPEC_TEMPLATES: dict[str, str] = {
    "decision-cards": "Decision cards",
    "superpowers": "Superpowers spec",
}
DEFAULT_SPEC_TEMPLATE = "decision-cards"
# Where an approved spec goes: on into the pipeline's later steps, or saved on the ticket for a later run to start from.
DESTINATIONS = ("pipeline", "spec-only")


class PipelineError(ValueError):
    """A pipeline file that is not valid, or a pipeline name that is not defined."""


@dataclass(frozen=True)
class PipelineStep:
    type: str
    agent: str = ""
    may_ask: bool = False
    commands: tuple[str, ...] = ()
    on_fail: str = "fail"


@dataclass(frozen=True)
class Pipeline:
    id: str
    name: str
    steps: tuple[PipelineStep, ...]
    # The template a shaping session follows when the person picks none at Start. Only a pipeline with a `shape` step uses it.
    spec_template: str = DEFAULT_SPEC_TEMPLATE
    # `spec-only` ends the run at the approved spec. Only a pipeline with a `shape` step may name it.
    destination: str = "pipeline"

    def runnable(self) -> bool:
        flow = tuple(s.type for s in self.steps if s.type not in OPTIONAL_STEPS)
        # A shaping phase ends in an approved spec that stands in for the plan, so its pipeline has no plan steps.
        shaped = any(s.type == "shape" for s in self.steps)
        if self.destination == "spec-only":
            return shaped and flow == SPEC_ONLY_FLOW
        return flow == (SHAPED_FLOW if shaped else BUILT_IN_FLOW)

    def plain(self) -> dict:
        """The pipeline as plain values, for workflow input and the run view."""
        return {
            "id": self.id,
            "name": self.name,
            "spec_template": self.spec_template,
            "destination": self.destination,
            "steps": [
                {
                    "type": s.type,
                    "agent": s.agent,
                    "may_ask": s.may_ask,
                    "commands": list(s.commands),
                    "on_fail": s.on_fail,
                }
                for s in self.steps
            ],
        }


@dataclass(frozen=True)
class Registry:
    pipelines: tuple[Pipeline, ...] = field(default_factory=tuple)
    default: str = "default"

    def get(self, pipeline_id: str | None) -> Pipeline:
        """The pipeline for an id, or the default one when none is named."""
        wanted = pipeline_id or self.default
        for p in self.pipelines:
            if p.id == wanted:
                return p
        raise PipelineError(f"unknown pipeline {wanted!r}")


def _step(raw: dict, pid: str, agents: set[str] | None) -> PipelineStep:
    if not isinstance(raw, dict):
        raise PipelineError(f"pipeline {pid}: a step must be a mapping")
    stype = str(raw.get("type", ""))
    if stype not in STEP_TYPES:
        raise PipelineError(f"pipeline {pid}: unknown step type {stype!r}")
    extra, required = STEP_TYPES[stype]
    for key in raw:
        if key not in COMMON | extra:
            raise PipelineError(f"pipeline {pid}: step {stype} has an unknown setting {key!r}")
    for key in required:
        if not raw.get(key):
            raise PipelineError(f"pipeline {pid}: step {stype} needs {key}")
    agent = str(raw.get("agent") or "")
    if agent and agents is not None and agent not in agents:
        raise PipelineError(f"pipeline {pid}: step {stype} names unknown agent {agent!r}")
    on_fail = str(raw.get("on_fail") or "fail")
    if on_fail not in ON_FAIL:
        raise PipelineError(f"pipeline {pid}: on_fail must be one of {', '.join(ON_FAIL)}")
    return PipelineStep(
        type=stype,
        agent=agent,
        may_ask=bool(raw.get("may_ask", False)),
        commands=tuple(str(c) for c in raw.get("commands") or ()),
        on_fail=on_fail,
    )


def parse(text: str, agents: set[str] | None = None) -> Pipeline:
    """One pipeline from YAML. `agents`, when given, is the roster a step may name."""
    data = YAML(typ="safe").load(text) or {}
    pid = str(data.get("id", ""))
    if not PIPELINE_ID.fullmatch(pid):
        raise PipelineError(f"invalid pipeline id {pid!r}")
    steps = tuple(_step(s, pid, agents) for s in data.get("steps") or ())
    if not steps:
        raise PipelineError(f"pipeline {pid} has no steps")
    template = str(data.get("spec_template") or DEFAULT_SPEC_TEMPLATE)
    if template not in SPEC_TEMPLATES:
        raise PipelineError(
            f"pipeline {pid}: spec_template must be one of {', '.join(SPEC_TEMPLATES)}"
        )
    destination = str(data.get("destination") or "pipeline")
    if destination not in DESTINATIONS:
        raise PipelineError(f"pipeline {pid}: destination must be one of {', '.join(DESTINATIONS)}")
    if destination == "spec-only" and not any(s.type == "shape" for s in steps):
        raise PipelineError(f"pipeline {pid}: a spec-only pipeline needs a shape step")
    return Pipeline(pid, str(data.get("name") or pid), steps, template, destination)


def load_dir(
    path: str | Path, agents: set[str] | None = None, default: str = "default"
) -> Registry:
    """Every `*.yaml` pipeline in a directory. The default pipeline must exist and ids must be unique."""
    found = [parse(f.read_text(), agents) for f in sorted(Path(path).glob("*.yaml"))]
    ids = [p.id for p in found]
    if len(set(ids)) != len(ids):
        raise PipelineError("duplicate pipeline id")
    if default not in ids:
        raise PipelineError(f"no pipeline with id {default}")
    return Registry(tuple(found), default)
