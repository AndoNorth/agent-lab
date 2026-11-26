import pytest

from agent_runner import workspace as ws
from agent_runner.harness import AdapterOutput
from agent_runner.harness.claude_code import ALLOWED_TOOLS as CC_ALLOWED
from agent_runner.harness.claude_code import ClaudeCodeHarness, build_prompt
from agent_runner.jobs import JobManager
from agent_runner.plan_prompt import build_plan_prompt, parse_plan_reply

from .conftest import ScriptedHarness, finished, remote_branches, request
from .test_jobs import FakeSecrets

TOKEN = "sk-ant-oat01-test"
PLAN_JSON = (
    '```json\n{"outcome": "plan", "plan_md": "## Plan\\n1. Do it", "confidence": "high"}\n```'
)


def test_parse_plan_reply_accepts_fenced_json():
    reply = f"Here you go.\n{PLAN_JSON}\nDone."
    assert parse_plan_reply(reply) == {
        "outcome": "plan",
        "plan_md": "## Plan\n1. Do it",
        "confidence": "high",
    }


def test_parse_plan_reply_turns_prose_into_a_plan():
    out = parse_plan_reply("## Plan\n1. Edit app.py")
    assert out["outcome"] == "plan" and out["plan_md"] == "## Plan\n1. Edit app.py"
    assert out["confidence"] == "low"


@pytest.mark.parametrize(
    "garbage", ["", "   ", "{", '{"outcome": ', "[1, 2]", '{"outcome": 7}', "null"]
)
def test_parse_plan_reply_never_raises(garbage):
    assert parse_plan_reply(garbage)["outcome"] == "plan"


def test_parse_plan_reply_returns_questions_when_allowed():
    reply = '{"outcome": "questions", "questions": [{"text": "Which hash?"}, "Which header?"]}'
    out = parse_plan_reply(reply)
    assert out["outcome"] == "questions"
    assert [q["text"] for q in out["questions"]] == ["Which hash?", "Which header?"]


def test_prompt_names_the_ticket_feedback_answers_and_the_question_rule():
    ticket = {
        "key": "HOOK-102",
        "title": "Sign payloads",
        "body": "b",
        "acceptance_criteria": ["c1"],
    }
    digest = {"files": ["a.py"], "readme": "# r", "snippets": [{"path": "a.py", "text": "x=1"}]}
    ask = build_plan_prompt(
        ticket, digest, "tighter", [{"question": "Which hash?", "answer": "sha"}], True
    )
    assert "HOOK-102" in ask and "tighter" in ask and "- Which hash?: sha" in ask and "a.py" in ask
    assert "None" not in ask
    assert "questions" in ask
    assert "must not ask" in build_plan_prompt(ticket, digest, None, None, False)


def plan_request(**over):
    base = {
        "kind": "plan",
        "digest": {"files": ["a.py"]},
        "job_id": "run-2-aaaaaaaa-plan-1",
        "branch": "agent/run-2-aaaaaaaa-plan-1",
        "secret_handle": "h-1",
    }
    base.update(over)
    r = request(job_id=base["job_id"], branch=base["branch"])
    return r.model_copy(
        update={k: base[k] for k in ("kind", "digest", "secret_handle")} | {"plan_md": ""}
    )


async def test_plan_job_commits_nothing(settings, remote, monkeypatch):
    calls = []
    for name in ("stage", "commit", "push"):
        real = getattr(ws, name)

        async def spy(*a, _n=name, _r=real, **k):
            calls.append(_n)
            return await _r(*a, **k)

        monkeypatch.setattr(ws, name, spy)

    async def script(inp):
        return AdapterOutput("done", PLAN_JSON)

    harness = ScriptedHarness(script)
    manager = JobManager(settings, harness, secrets=FakeSecrets(TOKEN))
    await manager.start(plan_request())
    result = (await finished(manager, "run-2-aaaaaaaa-plan-1")).result

    assert calls == []
    assert remote_branches(remote) == ["main"]
    assert result.outcome == "done" and result.plan["plan_md"] == "## Plan\n1. Do it"
    (inp,) = harness.inputs
    assert inp.task.read_only and inp.run_token == TOKEN
    assert "Ticket" in inp.task.prompt


async def test_plan_job_result_is_scrubbed_of_the_run_token(settings):
    async def script(inp):
        return AdapterOutput("done", f"plan with {TOKEN} inside")

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets(TOKEN))
    await manager.start(plan_request())
    state = await finished(manager, "run-2-aaaaaaaa-plan-1")

    assert TOKEN not in state.model_dump_json()
    assert "***" in state.result.plan["plan_md"]


async def test_plan_job_demotes_questions_when_not_allowed(settings):
    async def script(inp):
        return AdapterOutput("done", '{"outcome": "questions", "questions": ["why?"]}')

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets(TOKEN))
    await manager.start(plan_request())
    state = await finished(manager, "run-2-aaaaaaaa-plan-1")
    assert state.result.plan["outcome"] == "plan"


async def test_a_failed_plan_job_has_no_plan(settings):
    from agent_runner.models import Failure

    async def script(inp):
        return AdapterOutput("failed", failure=Failure(reason="harness_error", message="boom"))

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets(TOKEN))
    await manager.start(plan_request())
    result = (await finished(manager, "run-2-aaaaaaaa-plan-1")).result
    assert result.outcome == "failed" and result.plan is None


def test_the_claude_session_for_a_plan_is_read_only(monkeypatch, tmp_path):
    from agent_runner.harness import AdapterInput, Limits, Task

    monkeypatch.setattr("shutil.which", lambda _: "/bin/claude")
    h = ClaudeCodeHarness()
    inp = AdapterInput(
        workspace=tmp_path,
        task=Task({}, "", prompt="PLAN PROMPT", read_only=True),
        limits=Limits(1, 1),
        model="mock/fixed",
        base_url="",
        progress=lambda p: None,
    )
    cmd = h.command(inp)
    assert cmd[cmd.index("--allowedTools") + 1] == "Read,Glob,Grep"
    assert cmd[cmd.index("--tools") + 1] == "Read,Glob,Grep"
    assert build_prompt(inp) == "PLAN PROMPT"
    assert "Edit" in CC_ALLOWED


def test_parse_plan_reply_skips_an_unrelated_fenced_object_and_keeps_zero_confidence():
    reply = '```json\n{"a": 1}\n```\n{"outcome": "plan", "plan_md": "P", "confidence": 0}'
    assert parse_plan_reply(reply) == {"outcome": "plan", "plan_md": "P", "confidence": "0"}


def preflight_request():
    r = request(job_id="run-2-aaaaaaaa-preflight-0", branch="agent/run-2-aaaaaaaa-preflight-0")
    return r.model_copy(update={"kind": "preflight", "plan_md": ""})


async def test_preflight_job_needs_no_checkout_and_no_token(settings, remote):
    async def script(inp):
        assert inp.task.preflight and inp.run_token is None
        return AdapterOutput("done", "PREFLIGHT OK")

    harness = ScriptedHarness(script)
    harness.runs_preflight = True
    manager = JobManager(settings, harness)
    await manager.start(preflight_request())
    result = (await finished(manager, "run-2-aaaaaaaa-preflight-0")).result
    assert result.outcome == "done" and result.summary == "PREFLIGHT OK"
    assert remote_branches(remote) == ["main"]


async def test_preflight_is_skipped_by_a_harness_with_no_lab_host(settings):
    harness = ScriptedHarness()
    manager = JobManager(settings, harness)
    await manager.start(preflight_request())
    result = (await finished(manager, "run-2-aaaaaaaa-preflight-0")).result
    assert result.outcome == "done" and "skipped" in result.summary
    assert harness.inputs == []
