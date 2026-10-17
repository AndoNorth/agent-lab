"""The runner against the repo the `local` code host serves: seeded by the seed step, with its pre-receive hook."""

import dataclasses
import os
import stat
import subprocess

import pytest

from agent_runner import workspace as ws
from agent_runner.gitops import GitError
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager
from local_backend.seed import seed

from .conftest import PATCHES, SANDBOX, finished, remote_branches, request, sh

TICKET = {"id": "HOOK-102", "key": "HOOK-102", "title": "Sign webhook payloads with HMAC-SHA256"}


@pytest.fixture
async def local_git(tmp_path):
    """AIATM_LOCAL_GIT_DIR as the seed step makes it. The test user stands in for the runner's user."""
    root = tmp_path / "local-git"
    await seed(root, SANDBOX, os.getuid(), os.getuid())
    return root


async def test_a_job_pushes_its_branch_to_the_local_repo_with_the_commit(settings, local_git):
    repo = local_git / "repo.git"
    manager = JobManager(
        dataclasses.replace(settings, git_clone_url=str(repo)), FakeHarness(PATCHES)
    )

    await manager.start(request(branch="agent/HOOK-102-aaaaaaaa", ticket=TICKET))
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done" and result.commit_count == 1
    assert remote_branches(repo) == ["agent/HOOK-102-aaaaaaaa", "main"]
    assert sh("rev-parse", "agent/HOOK-102-aaaaaaaa", cwd=repo).strip() == result.commit_sha
    assert "src/acme/webhooks.py" in sh("show", "--stat", "--format=", result.commit_sha, cwd=repo)


async def test_a_push_to_the_base_branch_is_rejected_by_the_hook(tmp_path, local_git):
    repo = local_git / "repo.git"
    publish = tmp_path / "publish"
    await ws.clone_branch(str(repo), "main", "agent/x-1", publish, None)
    (publish / "NOTE.md").write_text("straight to main\n")
    await ws.stage(publish)
    await ws.commit(publish, "change", "job-1")
    before = sh("rev-parse", "main", cwd=repo)

    with pytest.raises(GitError, match="base branch"):
        await ws.git(["push", "--quiet", "origin", "HEAD:refs/heads/main"], cwd=publish)
    with pytest.raises(GitError, match="base branch"):
        await ws.git(["push", "--quiet", "origin", "--delete", "main"], cwd=publish)
    await ws.push(publish, "agent/x-1", None)

    assert sh("rev-parse", "main", cwd=repo) == before
    assert remote_branches(repo) == ["agent/x-1", "main"]


def test_nothing_in_the_repo_is_writable_by_another_user(local_git):
    repo = local_git / "repo.git"

    assert all(not stat.S_IMODE(p.lstat().st_mode) & 0o022 for p in [repo, *repo.rglob("*")])


@pytest.mark.skipif(os.getuid() != 0, reason="needs root to run a process as another user")
def test_a_process_running_as_another_user_cannot_write_the_repo(tmp_path):
    import asyncio

    root = tmp_path / "local-git"
    tmp_path.chmod(0o755)
    asyncio.run(seed(root, SANDBOX, 10001, 10001))

    def as_harness() -> None:
        os.setgid(10002)
        os.setuid(10002)

    for target in ("repo.git/planted", "repo.git/refs/heads/planted", "repo.git/hooks/pre-receive"):
        tried = subprocess.run(
            ["sh", "-c", f"echo x > {root / target}"], preexec_fn=as_harness, capture_output=True
        )
        assert tried.returncode != 0
