import dataclasses
import json

import pytest

from agent_runner.artifacts import ArtifactStore
from agent_runner.harness import AdapterOutput
from agent_runner.jobs import JobManager
from agent_runner.models import JobRequest

from .conftest import ScriptedHarness, finished, request, write_out
from .test_jobs import FakeSecrets

RUN = "run-2-aaaaaaaa"
JOB = f"{RUN}-shape-1"
SPEC = (
    "---\nfactory:\n  domains: [backend]\n  profile: backend\n  hot_reload: false\n  validation: unit tests\n---\n\n"
    "## Spec\n\nSign the body.\n"
)


def decision(did: str, status: str = "open", answer: str | None = None) -> dict:
    return {
        "id": did,
        "title": f"Decide {did}",
        "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
        "recommended": "a",
        "status": status,
        "answer": answer,
    }


def files(*decisions: dict, spec: str = SPEC) -> dict[str, str]:
    body = {"destination": "Ship it", "decisions": list(decisions)}
    return {"decisions.json": json.dumps(body), "spec.md": spec}


def wrote(inp, *decisions: dict, spec: str = SPEC, more: dict | None = None) -> AdapterOutput:
    """The session writes its files and says something that is not read."""
    write_out(inp, files(*decisions, spec=spec) | (more or {}))
    return AdapterOutput("done", "Done, the files are written.")


def job(sha: str, **over) -> JobRequest:
    base = request(job_id=JOB, branch="agent/run-2-aaaaaaaa-shape-1")
    return JobRequest.model_validate(
        base.model_dump() | {"kind": "shape", "plan_md": "", "base_sha": sha} | over
    )


def answer(store: ArtifactStore, round_no: int, *ids: str) -> None:
    body = {"round": round_no, "answers": [{"decision_id": i, "option_id": "b"} for i in ids]}
    store.put(RUN, "answers.json", json.dumps(body), writer="engine", step="answer_decisions")


def run_shape(settings, store, script, request_):
    harness = ScriptedHarness(script)
    manager = JobManager(settings, harness, secrets=FakeSecrets(), artifacts=store)
    return manager, harness


async def settle(manager, request_):
    await manager.start(request_)
    return (await finished(manager, JOB)).result


async def test_the_first_round_stores_decisions_and_a_spec_and_stages_the_investigation(
    settings, store, sha
):
    store.put(
        RUN,
        "investigation.md",
        f"---\ntag: bug\nsize: small\nbase_sha: {sha}\n---\n\nfindings\n",
        writer="session",
        step="investigate",
    )
    seen = {}

    async def script(inp):
        seen["investigation"] = (inp.workspace / ".factory" / "investigation.md").read_text()
        seen["answers"] = (inp.workspace / ".factory" / "answers.json").exists()
        return wrote(inp, decision("d1"), decision("d2"))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    assert [(a["name"], a["version"]) for a in result.artifacts] == [
        ("decisions.json", 1),
        ("spec.md", 1),
    ]
    assert result.artifacts[0]["head"] == {"open": ["d1", "d2"]}
    assert "findings" in seen["investigation"] and seen["answers"] is False
    assert "first round" in harness.inputs[0].task.prompt
    assert harness.inputs[0].task.read_only
    stored = store.get(RUN, "decisions.json")[0]
    assert (stored.writer, stored.step, stored.job_id) == ("session", "shape", JOB)


async def test_answers_are_staged_and_an_answered_decision_must_be_closed(settings, store, sha):
    store.put(
        RUN,
        "decisions.json",
        files(decision("d1"), decision("d2"))["decisions.json"],
        writer="session",
        step="shape",
    )
    answer(store, 1, "d1")

    async def script(inp):
        assert (inp.workspace / ".factory" / "answers.json").exists()
        return wrote(inp, decision("d1", "closed", "b"), decision("d2"))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done" and result.artifacts[0]["head"] == {"open": ["d2"]}
    assert "answered some decisions" in harness.inputs[0].task.prompt


async def test_a_reply_that_leaves_an_answered_decision_open_gets_one_repair(settings, store, sha):
    answer(store, 1, "d1")
    rounds = iter(
        [
            (decision("d1"), decision("d2")),
            (decision("d1", "closed", "b"), decision("d2")),
        ]
    )

    async def script(inp):
        return wrote(inp, *next(rounds))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    assert "decision d1 was answered and must be closed" in harness.inputs[1].task.prompt


async def test_a_session_cannot_close_a_decision_nobody_answered(settings, store, sha):
    async def script(inp):
        return wrote(inp, decision("d1", "closed", "a"), decision("d2"))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and len(harness.inputs) == 2
    assert "decision d1 is closed but no person answered it" in result.failure.message
    assert store.listing(RUN) == []


async def test_a_reply_with_text_and_no_files_is_not_read_and_the_missing_files_are_refused(
    settings, store, sha
):
    """The session's words used to have to start with a marker line; now only its files count."""

    async def script(inp):
        return AdapterOutput("done", "I have what I need. Here is the final reply, no markers.")

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and result.artifacts == []
    assert "decisions.json" in harness.inputs[1].task.prompt
    assert "was not written" in result.failure.message


async def test_words_before_any_marker_no_longer_fail_a_session_that_wrote_its_files(
    settings, store, sha
):
    async def script(inp):
        write_out(inp, files(decision("d1")))
        return AdapterOutput(
            "done", "I have what I need. Here is the final reply:\n\n=== spec.md ===\nnot the spec"
        )

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done" and len(harness.inputs) == 1
    assert "Sign the body." in store.get(RUN, "spec.md")[1]


async def test_a_repair_turn_names_only_the_bad_file_and_keeps_the_good_one(settings, store, sha):
    attempts = []

    async def script(inp):
        attempts.append(sorted(p.name for p in (inp.workspace / inp.task.out_dir).iterdir()))
        if len(attempts) == 1:
            return wrote(inp, decision("d1"), spec="no front matter")
        write_out(inp, {"spec.md": SPEC})
        return AdapterOutput("done", "Fixed the spec.")

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    repair = harness.inputs[1].task.prompt
    assert "spec.md: front matter is missing" in repair
    assert "Rewrite only .factory/out/spec.md." in repair
    note = repair.split("Your earlier files were refused:")[1].split("\n\n")[0]
    assert "decisions.json" not in note
    assert attempts[1] == ["decisions.json", "spec.md"]
    assert [a["version"] for a in result.artifacts] == [1, 1]


async def test_a_bad_schema_in_either_section_is_refused(settings, store, sha):
    async def script(inp):
        return wrote(inp, decision("d1"), spec="no front matter")

    manager, _ = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and "front matter is missing" in result.failure.message
    assert store.listing(RUN) == []


async def test_a_spec_gate_rework_tells_the_session_to_revise_and_open_nothing(
    settings, store, sha
):
    store.put(
        RUN,
        "feedback.json",
        json.dumps({"gate": "spec", "text": "Add rollback"}),
        writer="engine",
        step="approve_spec",
    )

    async def script(inp):
        assert "Add rollback" in (inp.workspace / ".factory" / "feedback.json").read_text()
        return wrote(inp, decision("d1"))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha, revise=True))

    assert result.outcome == "done"
    assert "sent the spec back" in harness.inputs[0].task.prompt


def test_decision_visual_must_be_a_visual_name():
    from agent_runner.artifacts import Decision

    ok = decision("d1") | {"visual": {"artifact": "visual-a.html"}}
    assert Decision.model_validate(ok).visual.artifact == "visual-a.html"
    with pytest.raises(ValueError):
        Decision.model_validate(decision("d1") | {"visual": {"artifact": "../x.html"}})


async def test_a_decision_visual_is_stored_beside_the_decisions(settings, store, sha):
    with_visual = decision("d1") | {"visual": {"artifact": "visual-flow.html"}}

    async def script(inp):
        return wrote(inp, with_visual, decision("d2"), more={"visual-flow.html": "<p>flow</p>"})

    manager, _ = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    assert [a["name"] for a in result.artifacts] == [
        "decisions.json",
        "spec.md",
        "visual-flow.html",
    ]
    assert store.get(RUN, "visual-flow.html")[1] == "<p>flow</p>"


async def test_a_visual_without_its_file_is_refused_and_only_it_is_asked_for(settings, store, sha):
    with_visual = decision("d1") | {"visual": {"artifact": "visual-flow.html"}}

    async def script(inp):
        return wrote(inp, with_visual, decision("d2"))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and len(harness.inputs) == 2
    assert "Rewrite only .factory/out/visual-flow.html." in harness.inputs[1].task.prompt


async def test_a_session_job_clones_a_remote_with_the_stack_credentials(
    settings, store, sha, monkeypatch
):
    """A target with no mirror is cloned from the code host, which refuses an anonymous clone of a private repo."""
    from agent_runner import workspace as ws

    seen = {}
    real = ws.clone_at

    async def spy(url, ref, dest, creds=None):
        seen["creds"] = creds
        return await real(url, ref, dest, creds)

    monkeypatch.setattr(ws, "clone_at", spy)
    settings = dataclasses.replace(settings, git_username="oauth2", git_token="tok-123")

    async def script(inp):
        return wrote(inp, decision("d1"))

    manager, _ = run_shape(settings, store, script, None)
    await settle(manager, job(sha))

    assert (seen["creds"].username, seen["creds"].token) == ("oauth2", "tok-123")


@pytest.mark.parametrize(
    "template,words",
    [
        (None, None),
        ("decision-cards", ["Spec template: decision cards", "tradeoff"]),
        (
            "superpowers",
            ["Spec template: superpowers spec", "no plan breakdown", "`approaches` set"],
        ),
    ],
)
async def test_each_spec_template_changes_the_prompt_and_none_leaves_it_as_before(
    settings, store, sha, template, words
):
    """The ask: two templates, decision cards and the superpowers spec, over one spec.json."""

    async def script(inp):
        return wrote(inp, decision("d1"))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha, spec_template=template))

    prompt = harness.inputs[0].task.prompt
    assert result.outcome == "done"
    if words is None:
        assert "Spec template" not in prompt
    for word in words or ():
        assert word in prompt
