from pathlib import Path

import pytest

import pipelines
from pipelines import PipelineError

TEMPLATE = Path(__file__).resolve().parents[3] / "workspace-template"

GOOD = """
id: backend
name: Backend
steps:
  - type: fetch_ticket
  - type: plan
    agent: worker
    may_ask: true
  - type: approve_plan
  - type: implement
  - type: validate
    commands: [make test, make lint]
    on_fail: feedback
  - type: open_mr
"""


def test_the_template_default_pipeline_is_the_built_in_flow():
    reg = pipelines.load_dir(
        TEMPLATE / "pipelines", agents={"worker", "observer", "shaper", "investigator"}
    )
    assert reg.default == "default"
    assert [s.type for s in reg.get(None).steps] == [
        "fetch_ticket",
        "plan",
        "approve_plan",
        "implement",
        "open_mr",
        "review_mr",
        "comment",
    ]


def test_a_validate_step_keeps_its_settings():
    p = pipelines.parse(GOOD)
    v = p.steps[4]
    assert v.type == "validate" and v.on_fail == "feedback"
    assert v.commands == ("make test", "make lint")
    assert p.steps[1].agent == "worker" and p.steps[1].may_ask is True


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda t: t.replace("type: plan", "type: bogus"), "unknown step type"),
        (lambda t: t.replace("commands: [make test, make lint]", ""), "needs commands"),
        (lambda t: t.replace("on_fail: feedback", "on_fail: shrug"), "on_fail"),
        (lambda t: t.replace("agent: worker", "agent: ghost"), "unknown agent"),
        (lambda t: t.replace("may_ask: true", "colour: red"), "unknown setting"),
        (lambda t: t.replace("id: backend", "id: Bad Id"), "invalid pipeline id"),
        (lambda t: t.split("steps:")[0] + "steps: []", "no steps"),
    ],
)
def test_a_pipeline_that_is_not_valid_is_refused_at_load(mutate, message):
    with pytest.raises(PipelineError, match=message):
        pipelines.parse(mutate(GOOD), agents={"worker"})


def test_a_directory_needs_a_default_and_unique_ids(tmp_path):
    (tmp_path / "a.yaml").write_text(GOOD)
    with pytest.raises(PipelineError, match="no pipeline with id default"):
        pipelines.load_dir(tmp_path)
    (tmp_path / "b.yaml").write_text(GOOD)
    with pytest.raises(PipelineError, match="duplicate pipeline id"):
        pipelines.load_dir(tmp_path, default="backend")


def test_an_unknown_pipeline_name_is_an_error():
    reg = pipelines.load_dir(TEMPLATE / "pipelines")
    with pytest.raises(PipelineError, match="unknown pipeline"):
        reg.get("nope")


def test_every_built_in_step_has_a_registry_entry():
    from ticket_agent.models import Step

    # `answer` is the gate an agent question opens, not a step a pipeline lists.
    assert {s.value for s in Step} - {"answer"} <= set(pipelines.STEP_TYPES)


def test_the_template_shaped_pipeline_runs_without_plan_steps_and_the_others_still_need_them():
    reg = pipelines.load_dir(
        TEMPLATE / "pipelines", agents={"worker", "observer", "shaper", "investigator"}
    )
    shaped = reg.get("shaped")
    assert shaped.runnable()
    assert not {"plan", "approve_plan"} & {s.type for s in shaped.steps}
    assert reg.get("investigate-first").runnable()


def test_a_shaped_pipeline_that_keeps_the_plan_steps_is_not_runnable():
    text = GOOD.replace(
        "steps:\n",
        "steps:\n  - type: shape\n  - type: answer_decisions\n  - type: approve_spec\n",
        1,
    )
    text = text.replace(
        "  - type: validate\n    commands: [make test, make lint]\n    on_fail: feedback\n", ""
    )
    assert not pipelines.parse(
        text, agents={"worker", "observer", "shaper", "investigator"}
    ).runnable()


# Interactive speccing, piece 4: a pipeline names the spec template its shaping session follows.
def test_the_template_shaped_pipeline_defaults_to_decision_cards_and_names_it():
    reg = pipelines.load_dir(
        TEMPLATE / "pipelines", agents={"worker", "observer", "shaper", "investigator"}
    )

    assert reg.get("shaped").spec_template == "decision-cards"
    assert reg.get("shaped").plain()["spec_template"] == "decision-cards"
    assert set(pipelines.SPEC_TEMPLATES) == {"decision-cards", "superpowers"}


def test_a_pipeline_may_default_to_the_superpowers_template_and_an_unknown_one_is_refused():
    agents = {"worker", "observer", "shaper", "investigator"}

    assert (
        pipelines.parse(
            GOOD.replace("name: Backend", "spec_template: superpowers"), agents
        ).spec_template
        == "superpowers"
    )
    with pytest.raises(PipelineError, match="spec_template"):
        pipelines.parse(GOOD.replace("name: Backend", "spec_template: wiki"), agents)


# Interactive speccing, story 9: a spec-only pipeline ends at the approved spec.
def test_the_template_spec_only_pipeline_is_runnable_and_names_its_destination():
    reg = pipelines.load_dir(
        TEMPLATE / "pipelines", agents={"worker", "observer", "shaper", "investigator"}
    )
    spec_only = reg.get("spec-only")

    assert spec_only.runnable() and spec_only.plain()["destination"] == "spec-only"
    assert [s.type for s in spec_only.steps] == [
        "fetch_ticket",
        "shape",
        "answer_decisions",
        "approve_spec",
    ]
    # The other pipelines still go on into the later steps.
    assert reg.get("shaped").destination == "pipeline"


def test_a_spec_only_pipeline_needs_a_shape_step_and_may_not_go_on_to_the_build():
    agents = {"worker", "shaper"}
    with pytest.raises(PipelineError, match="needs a shape step"):
        pipelines.parse("id: x\ndestination: spec-only\nsteps:\n  - type: fetch_ticket\n", agents)
    with pytest.raises(PipelineError, match="destination must be one of"):
        pipelines.parse(
            "id: x\ndestination: elsewhere\nsteps:\n  - type: fetch_ticket\n  - type: shape\n",
            agents,
        )
    builds = pipelines.parse(
        "id: x\ndestination: spec-only\nsteps:\n  - type: fetch_ticket\n  - type: shape\n"
        "  - type: approve_spec\n  - type: implement\n  - type: open_mr\n",
        agents,
    )
    assert not builds.runnable()


# Intent (issue #174): a pipeline may list `baseline` after `prepare` and is still the runnable built-in flow.
def test_a_pipeline_may_list_a_baseline_step_after_prepare():
    steps = "\n".join(
        f"  - type: {t}"
        for t in ("fetch_ticket", "prepare", "baseline", *pipelines.BUILT_IN_FLOW[1:])
    )
    pipeline = pipelines.parse(f"id: with-baseline\nname: With baseline\nsteps:\n{steps}\n")

    assert [s.type for s in pipeline.steps][:3] == ["fetch_ticket", "prepare", "baseline"]
    assert pipeline.runnable()
