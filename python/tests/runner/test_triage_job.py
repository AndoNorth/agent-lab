"""The shape job's triage (docs/system-design/speccing-session.md, piece 3): the shaper rates decisions and the engine
decides which a person is asked, stores `spec.json` and rewrites the decisions view to match."""

import json

import pytest

from agent_runner.harness import AdapterOutput
from agent_runner.spec import Spec

from .conftest import finished, write_out
from .test_shape_job import RUN, SPEC, answer, job, run_shape, settle


def rated(did: str, impact: int, undo: int, unc: int, **over) -> dict:
    return {
        "id": did,
        "title": f"Decide {did}",
        "options": [{"id": "a", "label": "A", "tradeoff": "Simple"}, {"id": "b", "label": "B"}],
        "recommended": "a",
        "reason": "Matches src/app.py:12",
        "ratings": {"impact": impact, "undo_cost": undo, "uncertainty": unc},
        "status": "open",
        "answer": None,
    } | over


def wrote_rated(inp, decisions: list[dict]) -> AdapterOutput:
    body = {"destination": "Ship it", "decisions": decisions}
    write_out(inp, {"decisions.json": json.dumps(body), "spec.md": SPEC})
    return AdapterOutput("done", "Done.")


def twenty_four() -> list[dict]:
    """Six decisions above the floor of 12 (score 24), one low-rated call that reverses an ADR (score 2) and seventeen
    at score 9."""
    out = [rated(f"d{i}", 4, 3, 3) for i in range(1, 7)]
    out.append(rated("d7", 1, 1, 1, reverses=True))
    out += [rated(f"d{i}", 3, 2, 1) for i in range(8, 25)]
    return out


async def test_a_24_decision_round_asks_only_the_decisions_above_the_floor_and_the_adr_reversal(
    settings,
    store,
    sha,
):
    async def script(inp):
        return wrote_rated(inp, twenty_four())

    manager, _ = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    by_name = {a["name"]: a for a in result.artifacts}
    head = by_name["spec.json"]["head"]
    assert head["open"] == [f"d{i}" for i in range(1, 8)]
    assert head["counts"] == {"asked": 7, "agent": 17, "fact": 0, "reopened": 0}
    # The decisions view the web app reads matches the cut: the 17 agent calls are closed with their recommendation.
    assert by_name["decisions.json"]["head"]["open"] == [f"d{i}" for i in range(1, 8)]
    view = json.loads(store.get(RUN, "decisions.json")[1])
    agent_calls = [d for d in view["decisions"] if d["tier"] == "agent"]
    assert len(agent_calls) == 17 and {d["answer"] for d in agent_calls} == {"a"}
    stored = store.get(RUN, "spec.json")[0]
    assert (stored.writer, stored.step) == ("engine", "shape")


async def test_decisions_over_the_cap_wait_as_held_and_take_the_places_the_answers_free(
    settings,
    store,
    sha,
):
    many = [rated(f"d{i}", 5, 4, 4) for i in range(1, 13)]
    answered = {"d1", "d2", "d3"}
    rounds = iter(
        [
            many,
            [{**d, "status": "closed", "answer": "b"} if d["id"] in answered else d for d in many],
        ]
    )

    async def script(inp):
        return wrote_rated(inp, next(rounds))

    manager, _ = run_shape(settings, store, script, None)
    first = await settle(manager, job(sha))
    head = first.artifacts[-1]["head"]
    assert head["open"] == [f"d{i}" for i in range(1, 11)] and head["held"] == ["d11", "d12"]

    answer(store, 1, "d1", "d2", "d3")
    manager, _ = run_shape(settings, store, script, None)
    second_job = job(sha, job_id=f"{RUN}-shape-2", repo={"base": "main", "branch": "agent/shape-2"})
    await manager.start(second_job)
    second = (await finished(manager, second_job.job_id)).result
    head = second.artifacts[-1]["head"]
    assert head["open"] == [f"d{i}" for i in range(4, 14) if i <= 12]
    assert head["held"] == []
    spec = Spec.model_validate_json(store.get(RUN, "spec.json")[1])
    assert (spec.version, spec.parent) == (2, 1)
    assert {d.id for d in spec.decisions if d.answered_by == "person"} == {"d1", "d2", "d3"}


async def test_a_decision_without_ratings_among_rated_ones_is_refused_and_named(
    settings,
    store,
    sha,
):
    async def script(inp):
        return wrote_rated(inp, [rated("d1", 4, 3, 3), {**rated("d2", 1, 1, 1), "ratings": None}])

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and len(harness.inputs) == 2
    assert "missing on d2" in harness.inputs[1].task.prompt


async def test_a_person_reopening_a_decision_asks_it_again_until_they_answer_it(
    settings,
    store,
    sha,
):
    """Speccing story 5: Reopen moves a decision, here the agent's call, into the next round and counts it."""
    low = [rated("d1", 4, 3, 3), rated("d2", 1, 1, 1)]

    async def script(inp):
        return wrote_rated(inp, low)

    manager, _ = run_shape(settings, store, script, None)
    first = await settle(manager, job(sha))
    assert first.artifacts[-1]["head"]["open"] == ["d1"]
    assert first.artifacts[-1]["head"]["reopenable"] == ["d2"]

    store.put(
        RUN,
        "reopens.json",
        json.dumps({"decisions": ["d2"], "after_answers": 0}),
        writer="engine",
        step="approve_spec",
    )
    manager, _ = run_shape(settings, store, script, None)
    second_job = job(sha, job_id=f"{RUN}-shape-2", repo={"base": "main", "branch": "agent/shape-2"})
    await manager.start(second_job)
    second = (await finished(manager, second_job.job_id)).result

    head = second.artifacts[-1]["head"]
    assert head["open"] == ["d1", "d2"] and head["counts"]["reopened"] == 1
    spec = Spec.model_validate_json(store.get(RUN, "spec.json")[1])
    reopened = next(d for d in spec.decisions if d.id == "d2")
    assert (reopened.tier, reopened.status, reopened.reopens) == ("ask", "open", 1)
    assert not spec.blocking()


async def test_a_decision_answered_in_an_earlier_round_stays_closed_when_the_shaper_writes_it_open(
    settings,
    store,
    sha,
):
    """The shaper reads only the newest round of answers, so a round that answers one decision must not ask the
    other, already answered one again (found driving Reopen on the fake harness)."""
    rounds = iter(
        [
            [rated("d1", 5, 4, 4), rated("d2", 5, 4, 4)],
            [rated("d1", 5, 4, 4), rated("d2", 5, 4, 4, status="closed", answer="b")],
        ]
    )

    async def script(inp):
        return wrote_rated(inp, next(rounds))

    manager, _ = run_shape(settings, store, script, None)
    await settle(manager, job(sha))
    answer(store, 1, "d1", "d2")
    answer(store, 2, "d2")
    manager, _ = run_shape(settings, store, script, None)
    second_job = job(sha, job_id=f"{RUN}-shape-2", repo={"base": "main", "branch": "agent/shape-2"})
    await manager.start(second_job)
    result = (await finished(manager, second_job.job_id)).result

    assert result.artifacts[-1]["head"]["open"] == []
    spec = Spec.model_validate_json(store.get(RUN, "spec.json")[1])
    assert {d.id: (d.status, d.answer) for d in spec.decisions} == {
        "d1": ("closed", "b"),
        "d2": ("closed", "b"),
    }


@pytest.mark.parametrize("template", ["decision-cards", "superpowers"])
async def test_the_first_spec_json_names_the_template_the_run_started_with(
    settings, store, sha, template
):
    """The ask: speccing story 8 proves the session on both templates, and a spec the engine files as decision cards
    on a superpowers run sends the viewer and the next round down the wrong template."""

    async def script(inp):
        return wrote_rated(inp, [rated("d1", 4, 3, 3)])

    manager, _ = run_shape(settings, store, script, None)
    await settle(manager, job(sha, spec_template=template))

    assert Spec.model_validate_json(store.get(RUN, "spec.json")[1]).template == template
