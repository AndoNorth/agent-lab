import pytest

from agent_runner.artifacts import ArtifactStore
from agent_runner.harness import AdapterOutput
from agent_runner.jobs import JobManager
from agent_runner.models import Failure, JobRequest, Usage

from .conftest import ScriptedHarness, finished, remote_branches, request, sh
from .test_jobs import FakeSecrets

TOKEN = "sk-ant-oat01-test"
JOB = "run-2-aaaaaaaa-investigate-1"


def investigation(sha: str, body: str = "## Findings\n\nThe hook signs at `hooks.py:12`.") -> str:
    return f"---\ntag: bug\nsize: small\nbase_sha: {sha}\ncandidates: [hooks.py]\n---\n\n{body}\n"


def job(sha: str | None = None, **over):
    base = request(job_id=JOB, branch="agent/run-2-aaaaaaaa-investigate-1")
    return JobRequest.model_validate(
        base.model_dump()
        | {"kind": "investigate", "plan_md": "", "base_sha": sha, "secret_handle": "h-1"}
        | over
    )


@pytest.fixture
def store(tmp_path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "artifacts")


@pytest.fixture
def sha(remote) -> str:
    return sh("rev-parse", "main", cwd=remote).strip()


def manager_for(settings, store, script):
    harness = ScriptedHarness(script)
    return JobManager(settings, harness, secrets=FakeSecrets(TOKEN), artifacts=store), harness


async def test_a_valid_investigation_is_stored_as_a_session_artifact(settings, remote, store, sha):
    seen = {}

    async def script(inp):
        seen["context"] = (inp.workspace / ".factory" / "in-flight.json").read_text()
        return AdapterOutput("done", investigation(sha), usage=Usage(requests=2), turns=3)

    manager, harness = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "done", result.failure
    assert result.artifact["name"] == "investigation.md" and result.artifact["version"] == 1
    version, content = store.get("run-2-aaaaaaaa", "investigation.md")
    assert (version.writer, version.step, version.job_id) == ("session", "investigate", JOB)
    assert "hooks.py:12" in content
    assert seen["context"] == '{"runs": []}'
    (inp,) = harness.inputs
    assert inp.task.read_only and inp.run_token == TOKEN
    assert sha in inp.task.prompt
    assert remote_branches(remote) == ["main"]


async def test_the_session_works_at_the_pinned_commit(settings, remote, store, sha, tmp_path):
    clone = tmp_path / "moved"
    sh("clone", str(remote), str(clone))
    (clone / "later.txt").write_text("later")
    sh("add", "-A", cwd=clone)
    sh("commit", "-m", "later", cwd=clone)
    sh("push", "origin", "main", cwd=clone)
    seen = {}

    async def script(inp):
        seen["later"] = (inp.workspace / "later.txt").exists()
        return AdapterOutput("done", investigation(sha))

    manager, _ = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "done" and seen["later"] is False


async def test_an_invalid_reply_gets_one_repair_with_the_errors(settings, store, sha):
    replies = iter(["no front matter here", investigation(sha)])

    async def script(inp):
        return AdapterOutput("done", next(replies), usage=Usage(requests=1), turns=1)

    manager, harness = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "done" and result.usage.requests == 2 and result.turns == 2
    assert "front matter is missing" in harness.inputs[1].task.prompt
    assert "no front matter here" in harness.inputs[1].task.prompt
    assert store.get("run-2-aaaaaaaa", "investigation.md")[0].version == 1


async def test_two_invalid_replies_fail_the_job_and_store_nothing(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", "still no front matter")

    manager, harness = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "failed" and result.artifact is None
    assert "failed validation twice" in result.failure.message
    assert len(harness.inputs) == 2
    assert store.listing("run-2-aaaaaaaa") == []
    # The last rejected reply stays on the job, so a person can see what the session said.
    assert "still no front matter" in result.log_tail


async def test_a_rejected_reply_kept_for_diagnosis_keeps_its_head_and_its_tail(
    settings, store, sha
):
    long_reply = "THE-START" + "x" * 5000 + "THE-END"

    async def script(inp):
        return AdapterOutput("done", long_reply)

    manager, _ = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.log_tail.startswith("THE-START") and result.log_tail.endswith("THE-END")
    assert len(result.log_tail) <= 2000


async def test_an_investigation_that_names_another_commit_is_refused(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", investigation("deadbeefdeadbeef"))

    manager, _ = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "failed" and f"base_sha must be {sha}" in result.failure.message


async def test_a_fenced_reply_is_accepted(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", f"```markdown\n{investigation(sha)}```")

    manager, _ = manager_for(settings, store, script)
    await manager.start(job(sha))
    assert (await finished(manager, JOB)).result.outcome == "done"


async def test_the_run_token_is_redacted_before_it_is_stored(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", investigation(sha, f"Found {TOKEN} in the env."))

    manager, _ = manager_for(settings, store, script)
    await manager.start(job(sha))
    state = await finished(manager, JOB)

    assert TOKEN not in store.get("run-2-aaaaaaaa", "investigation.md")[1]
    assert TOKEN not in state.model_dump_json()


async def test_a_failed_session_stores_nothing(settings, store, sha):
    async def script(inp):
        return AdapterOutput("failed", failure=Failure(reason="timeout", message="too slow"))

    manager, harness = manager_for(settings, store, script)
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "failed" and result.failure.reason == "timeout"
    assert len(harness.inputs) == 1 and store.listing("run-2-aaaaaaaa") == []


async def test_feedback_reaches_the_prompt(settings, store, sha):
    async def script(inp):
        return AdapterOutput("done", investigation(sha))

    manager, harness = manager_for(settings, store, script)
    await manager.start(job(sha, feedback="Look at the retry path too."))
    await finished(manager, JOB)

    assert "Look at the retry path too." in harness.inputs[0].task.prompt


async def test_a_runner_without_a_store_refuses_the_job(settings, sha):
    manager = JobManager(settings, ScriptedHarness(), secrets=FakeSecrets(TOKEN))
    await manager.start(job(sha))
    result = (await finished(manager, JOB)).result

    assert result.outcome == "failed" and "no artifact store" in result.failure.message


def test_a_base_sha_must_be_a_hex_commit():
    with pytest.raises(ValueError):
        job("../main")
