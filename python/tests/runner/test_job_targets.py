"""A job with a target clones from the mirror, runs in the scoped workspace, and pushes to the project on the code host."""

import dataclasses
import shutil

import pytest

from agent_runner.jobs import JobManager
from tests.runner.conftest import PATCHES, ScriptedHarness, finished, remote_branches, request, sh

REGISTRY = """
default: mono
targets:
  - {id: mono, name: Mono, kind: real, project: g/mono, mirror: mono, base: main, context: [README.md], verify: ["cd python && uv run --frozen pytest"]}
  - {id: nomirror, name: NoMirror, kind: real, project: g/none, mirror: absent, base: main}
"""


@pytest.fixture
def registry(tmp_path, monkeypatch):
    file = tmp_path / "targets.yaml"
    file.write_text(REGISTRY)
    monkeypatch.setenv("SFCT_TARGETS_FILE", str(file))


@pytest.fixture
def hosted(tmp_path, remote, settings, registry):
    """The code host serves g/mono.git, and a mirror of it sits under the mirror root. The default clone URL is wrong on purpose."""
    host = tmp_path / "host"
    (host / "g").mkdir(parents=True)
    shutil.copytree(remote, host / "g" / "mono.git")
    mirrors = tmp_path / "mirrors"
    mirrors.mkdir()
    sh("clone", "--mirror", str(host / "g" / "mono.git"), str(mirrors / "mono.git"))
    return dataclasses.replace(
        settings,
        git_clone_url="/does/not/exist.git",
        mirror_root=mirrors,
        git_host_url=str(host),
    ), host / "g" / "mono.git"


def targeted(job_id, target, workdir=""):
    req = request(job_id)
    req.repo.target = target
    req.repo.workdir = workdir
    return req


async def test_target_job_pushes_to_the_code_host_project_and_not_the_mirror(hosted):
    settings, host_repo = hosted
    harness = ScriptedHarness()
    manager = JobManager(settings, harness)

    await manager.start(targeted("run-2-aaaaaaaa-implement-1", "mono"))
    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result is not None
    assert harness.inputs[0].context == ("README.md",)
    # Intent (the dogfood pass): the target's verify commands reach the harness, which offers them to a session.
    assert harness.inputs[0].verify == ("cd python && uv run --frozen pytest",)
    assert harness.inputs[0].workdir == ""
    # The fake patch is not applied by this harness, so no commit happens, and the job must not have touched the mirror.
    assert "agent/2-aaaaaaaa" not in remote_branches(settings.mirror_root / "mono.git")


async def test_job_with_a_missing_mirror_fails_clearly(hosted):
    settings, _ = hosted
    manager = JobManager(settings, ScriptedHarness())

    await manager.start(targeted("run-2-aaaaaaaa-implement-1", "nomirror"))
    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result.outcome == "failed"
    assert state.result.failure.reason == "git_failed"
    assert "mirror" in state.result.failure.message


async def test_job_with_a_missing_workdir_fails_clearly(hosted):
    settings, _ = hosted
    manager = JobManager(settings, ScriptedHarness())

    await manager.start(targeted("run-2-aaaaaaaa-implement-1", "mono", "no/such/dir"))
    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result.outcome == "failed"
    assert "does not exist" in state.result.failure.message


async def test_target_job_with_the_fake_patch_pushes_a_branch_to_the_project(hosted):
    from agent_runner.harness.fake import FakeHarness

    settings, host_repo = hosted
    manager = JobManager(settings, FakeHarness(PATCHES))

    await manager.start(targeted("run-2-aaaaaaaa-implement-1", "mono"))
    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result.outcome == "done"
    assert "agent/2-aaaaaaaa" in remote_branches(host_repo)
    assert "agent/2-aaaaaaaa" not in remote_branches(settings.mirror_root / "mono.git")
