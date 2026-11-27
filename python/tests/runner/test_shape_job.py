import dataclasses
import json

import pytest

from agent_runner.artifacts import ArtifactError, ArtifactStore, split_shape_reply
from agent_runner.harness import AdapterOutput
from agent_runner.jobs import JobManager
from agent_runner.models import JobRequest

from .conftest import ScriptedHarness, finished, request, sh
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


def reply(*decisions: dict, spec: str = SPEC) -> str:
    body = {"destination": "Ship it", "decisions": list(decisions)}
    return f"=== decisions.json ===\n{json.dumps(body)}\n=== spec.md ===\n{spec}"


def job(sha: str, **over) -> JobRequest:
    base = request(job_id=JOB, branch="agent/run-2-aaaaaaaa-shape-1")
    return JobRequest.model_validate(
        base.model_dump() | {"kind": "shape", "plan_md": "", "base_sha": sha} | over
    )


@pytest.fixture
def store(tmp_path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "artifacts")


@pytest.fixture
def sha(remote) -> str:
    return sh("rev-parse", "main", cwd=remote).strip()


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
        return AdapterOutput("done", reply(decision("d1"), decision("d2")))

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
        reply(decision("d1"), decision("d2")).split("=== spec.md")[0].split("\n", 1)[1],
        writer="session",
        step="shape",
    )
    answer(store, 1, "d1")

    async def script(inp):
        assert (inp.workspace / ".factory" / "answers.json").exists()
        return AdapterOutput("done", reply(decision("d1", "closed", "b"), decision("d2")))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done" and result.artifacts[0]["head"] == {"open": ["d2"]}
    assert "answered some decisions" in harness.inputs[0].task.prompt


async def test_a_reply_that_leaves_an_answered_decision_open_gets_one_repair(settings, store, sha):
    answer(store, 1, "d1")
    replies = iter(
        [
            reply(decision("d1"), decision("d2")),
            reply(decision("d1", "closed", "b"), decision("d2")),
        ]
    )

    async def script(inp):
        return AdapterOutput("done", next(replies))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    assert "decision d1 was answered and must be closed" in harness.inputs[1].task.prompt


async def test_a_session_cannot_close_a_decision_nobody_answered(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", reply(decision("d1", "closed", "a"), decision("d2")))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and len(harness.inputs) == 2
    assert "decision d1 is closed but no person answered it" in result.failure.message
    assert store.listing(RUN) == []


async def test_a_reply_without_its_sections_is_repaired_then_refused(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", "here is a spec, no markers")

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed" and result.artifacts == []
    assert "=== decisions.json ===" in harness.inputs[1].task.prompt


async def test_a_bad_schema_in_either_section_is_refused(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", reply(decision("d1"), spec="no front matter"))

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
        return AdapterOutput("done", reply(decision("d1")))

    manager, harness = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha, revise=True))

    assert result.outcome == "done"
    assert "sent the spec back" in harness.inputs[0].task.prompt


def test_split_shape_reply_needs_both_sections_in_order():
    parts = split_shape_reply("=== decisions.json ===\n{}\n=== spec.md ===\nbody")
    assert parts == {"decisions.json": "{}", "spec.md": "body"}
    for bad in (
        "",
        "=== spec.md ===\nx\n=== decisions.json ===\n{}",
        "no markers at all, only a spec",
    ):
        with pytest.raises(ArtifactError):
            split_shape_reply(bad)


def test_split_shape_reply_ignores_text_before_the_first_marker():
    lead = "I have what I need. Here is the final reply:\n\n"
    parts = split_shape_reply(lead + "=== decisions.json ===\n{}\n=== spec.md ===\nbody")
    assert parts == {"decisions.json": "{}", "spec.md": "body"}


def test_split_shape_reply_strips_a_fence_around_the_whole_reply_or_a_section():
    whole = "```markdown\n=== decisions.json ===\n{}\n=== spec.md ===\nbody\n```"
    assert split_shape_reply(whole) == {"decisions.json": "{}", "spec.md": "body"}
    per_section = (
        "=== decisions.json ===\n```json\n{}\n```\n=== spec.md ===\n```markdown\nbody\n```"
    )
    assert split_shape_reply(per_section) == {"decisions.json": "{}", "spec.md": "body"}


def test_split_shape_reply_keeps_the_fences_a_spec_uses_itself():
    spec = "Run:\n\n```sh\ngo test ./...\n```\n\nDone."
    parts = split_shape_reply(f"=== decisions.json ===\n{{}}\n=== spec.md ===\n{spec}")
    assert parts["spec.md"] == spec


def test_split_shape_reply_says_why_an_out_of_order_reply_is_refused():
    with pytest.raises(ArtifactError) as err:
        split_shape_reply("=== spec.md ===\nx\n=== decisions.json ===\n{}")
    assert any("in this order" in line for line in err.value.detail)


def test_split_shape_reply_reads_visual_sections():
    parts = split_shape_reply(
        "=== decisions.json ===\n{}\n=== spec.md ===\nbody\n=== visual-a.html ===\n<p>hi</p>"
    )
    assert parts == {"decisions.json": "{}", "spec.md": "body", "visual-a.html": "<p>hi</p>"}


def test_decision_visual_must_be_a_visual_name():
    from agent_runner.artifacts import Decision

    ok = decision("d1") | {"visual": {"artifact": "visual-a.html"}}
    assert Decision.model_validate(ok).visual.artifact == "visual-a.html"
    with pytest.raises(ValueError):
        Decision.model_validate(decision("d1") | {"visual": {"artifact": "../x.html"}})


async def test_a_decision_visual_is_stored_beside_the_decisions(settings, store, sha):
    with_visual = decision("d1") | {"visual": {"artifact": "visual-flow.html"}}

    async def script(inp):
        return AdapterOutput(
            "done", reply(with_visual, decision("d2")) + "\n=== visual-flow.html ===\n<p>flow</p>"
        )

    manager, _ = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "done"
    assert [a["name"] for a in result.artifacts] == [
        "decisions.json",
        "spec.md",
        "visual-flow.html",
    ]
    assert store.get(RUN, "visual-flow.html")[1] == "<p>flow</p>"


async def test_a_visual_without_its_section_is_refused(settings, store, sha):
    with_visual = decision("d1") | {"visual": {"artifact": "visual-flow.html"}}

    async def script(inp):
        return AdapterOutput("done", reply(with_visual, decision("d2")))

    manager, _ = run_shape(settings, store, script, None)
    result = await settle(manager, job(sha))

    assert result.outcome == "failed"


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
        return AdapterOutput("done", reply(decision("d1")))

    manager, _ = run_shape(settings, store, script, None)
    await settle(manager, job(sha))

    assert (seen["creds"].username, seen["creds"].token) == ("oauth2", "tok-123")
