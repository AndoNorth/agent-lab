"""Intent (issue #174, alignment report slice A1): before work starts, the engine runs the target's verify commands on the
pinned base commit with no model and records what it found, so a later check can tell what the base already had wrong."""

import json

import pytest

from agent_runner.artifacts import ArtifactStore
from agent_runner.jobs import JobManager
from agent_runner.models import JobRequest

from .conftest import ScriptedHarness, finished, request, sh

JOB = "run-2-aaaaaaaa-baseline-1"


def registry(tmp_path, monkeypatch, commands, extra=""):
    file = tmp_path / "targets.yaml"
    file.write_text(
        "default: base\ntargets:\n"
        f"  - {{id: base, name: Base, kind: real, project: g/base, base: main, {extra} verify: {json.dumps(commands)}}}\n"
    )
    monkeypatch.setenv("SFCT_TARGETS_FILE", str(file))


def job(sha: str, job_id: str = JOB, run_id: str = "run-2-aaaaaaaa", timeout_s: float = 30.0):
    base = request(job_id=job_id, branch=f"agent/{job_id}", timeout_s=timeout_s)
    return JobRequest.model_validate(
        base.model_dump()
        | {
            "run_id": run_id,
            "kind": "baseline",
            "plan_md": "",
            "base_sha": sha,
            "repo": {"base": "main", "branch": f"agent/{job_id}", "target": "base"},
        }
    )


@pytest.fixture
def manager(settings, store, tmp_path):
    settings = settings.__class__(**{**settings.__dict__, "artifacts_dir": tmp_path / "cache"})
    environ = {"PATH": "/usr/bin:/bin", "DEPLOY_SECRET": "hunter2-never-for-a-repo-command"}
    return JobManager(settings, ScriptedHarness(), artifacts=store, environ=environ)


def stored(store: ArtifactStore, run_id: str = "run-2-aaaaaaaa") -> dict:
    return json.loads(store.get(run_id, "baseline.json")[1])


async def run(manager, sha, **over):
    await manager.start(job(sha, **over))
    return (await finished(manager, over.get("job_id", JOB))).result


async def test_a_red_base_is_recorded_per_command_and_does_not_fail_the_job(
    tmp_path, monkeypatch, manager, store, sha
):
    registry(tmp_path, monkeypatch, ["echo green", "echo broken; exit 3"])
    result = await run(manager, sha)

    assert result.outcome == "done"
    body = stored(store)
    assert body["status"] == "complete" and body["red"] == 1
    assert body["base_sha"] == sha and body["reused"] is False
    assert [(c["command"], c["exit_code"], c["result"]) for c in body["checks"]] == [
        ("echo green", 0, "pass"),
        ("echo broken; exit 3", 3, "fail"),
    ]
    assert "broken" in body["checks"][1]["output_tail"]
    assert result.artifact["head"]["failing"] == ["echo broken; exit 3"]
    version, _ = store.get("run-2-aaaaaaaa", "baseline.json")
    assert (version.writer, version.step, version.job_id) == ("engine", "baseline", JOB)


async def test_the_commands_run_at_the_pinned_commit_not_the_branch_tip(
    tmp_path, monkeypatch, manager, store, sha, remote
):
    later = tmp_path / "later"
    sh("clone", str(remote), str(later))
    (later / "later.txt").write_text("later")
    sh("add", "-A", cwd=later)
    sh("commit", "-m", "later", cwd=later)
    sh("push", "origin", "main", cwd=later)
    registry(tmp_path, monkeypatch, ["git rev-parse HEAD", "test ! -e later.txt"])

    await run(manager, sha)

    body = stored(store)
    assert sha in body["checks"][0]["output_tail"] and body["red"] == 0


async def test_a_command_gets_none_of_the_runners_secrets(
    tmp_path, monkeypatch, manager, store, sha
):
    registry(tmp_path, monkeypatch, ["printenv DEPLOY_SECRET || echo absent"])
    await run(manager, sha)

    tail = stored(store)["checks"][0]["output_tail"]
    assert "absent" in tail and "hunter2" not in tail


async def test_a_command_that_times_out_makes_the_baseline_incomplete_and_it_is_not_reused(
    tmp_path, monkeypatch, manager, store, sha
):
    marker = tmp_path / "runs"
    registry(tmp_path, monkeypatch, [f"echo x >> {marker}; sleep 30"])
    await run(manager, sha, timeout_s=0.5)
    first = stored(store)
    await run(
        manager, sha, job_id="run-3-bbbbbbbb-baseline-1", run_id="run-3-bbbbbbbb", timeout_s=0.5
    )

    assert first["status"] == "incomplete" and first["checks"][0]["result"] == "timeout"
    assert stored(store, "run-3-bbbbbbbb")["reused"] is False
    assert marker.read_text().count("x") == 2


async def test_a_command_the_shell_cannot_run_is_a_crash_and_incomplete(
    tmp_path, monkeypatch, manager, store, sha
):
    registry(tmp_path, monkeypatch, ["no-such-program-anywhere"])
    await run(manager, sha)

    body = stored(store)
    assert body["checks"][0]["result"] == "crash" and body["status"] == "incomplete"
    assert body["red"] == 0


async def test_a_complete_baseline_is_reused_by_the_next_run_of_the_same_commit_and_commands(
    tmp_path, monkeypatch, manager, store, sha
):
    marker = tmp_path / "runs"
    registry(tmp_path, monkeypatch, [f"echo x >> {marker}"])
    await run(manager, sha)
    await run(manager, sha, job_id="run-3-bbbbbbbb-baseline-1", run_id="run-3-bbbbbbbb")

    assert marker.read_text().count("x") == 1
    again = stored(store, "run-3-bbbbbbbb")
    assert again["reused"] is True and again["checks"][0]["result"] == "pass"


async def test_a_changed_command_list_does_not_reuse_the_old_baseline(
    tmp_path, monkeypatch, manager, store, sha
):
    registry(tmp_path, monkeypatch, ["echo one"])
    await run(manager, sha)
    registry(tmp_path, monkeypatch, ["echo one", "echo two"])
    await run(manager, sha, job_id="run-3-bbbbbbbb-baseline-1", run_id="run-3-bbbbbbbb")

    body = stored(store, "run-3-bbbbbbbb")
    assert body["reused"] is False and len(body["checks"]) == 2


async def test_a_target_with_no_verify_commands_stores_no_baseline(
    tmp_path, monkeypatch, manager, store, sha
):
    registry(tmp_path, monkeypatch, [])
    result = await run(manager, sha)

    assert result.outcome == "done" and result.artifact is None
    assert store.listing("run-2-aaaaaaaa") == []
