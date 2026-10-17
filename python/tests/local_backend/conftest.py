import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from local_backend.app import create_app
from local_backend.codehost import LocalCodeHost
from local_backend.seed import seed
from local_backend.tracker import FileTracker

ROOT = Path(__file__).resolve().parents[3]
SAMPLES = ROOT / "seeds" / "file-tracker"
SANDBOX = ROOT / "seeds" / "sandbox-package"
KEY = {"X-Integration-Key": "test-key"}
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "PATH": "/usr/bin:/bin:/usr/local/bin",
}


def sh(*args: str, cwd: Path) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "safe.directory=*", *args],
        cwd=cwd,
        env=GIT_ENV,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture(params=["tickets.json", "tickets.yaml"])
def ticket_file(request, tmp_path) -> Path:
    """A copy of each sample file, so every test runs against both formats."""
    target = tmp_path / request.param
    shutil.copy(SAMPLES / request.param, target)
    return target


@pytest.fixture
def git_root(tmp_path) -> Path:
    """AIATM_LOCAL_GIT_DIR as the seed step makes it, owned by the test user."""
    import asyncio

    root = tmp_path / "local-git"
    asyncio.run(seed(root, SANDBOX, os.getuid(), os.getuid()))
    return root


@pytest.fixture
def client(ticket_file, git_root) -> TestClient:
    return TestClient(
        create_app(FileTracker(ticket_file), LocalCodeHost(git_root), key=KEY["X-Integration-Key"]),
        headers=KEY,
    )


def push_branch(git_root: Path, branch: str, *, commit: bool = True) -> str:
    """Creates `branch` in the bare repo from main, with one more commit unless `commit` is false. Returns its tip."""
    repo = git_root / "repo.git"
    work = Path(tempfile.mkdtemp(dir=git_root.parent)) / "work"
    sh("clone", "--quiet", str(repo), str(work), cwd=git_root.parent)
    sh("checkout", "--quiet", "-b", branch, cwd=work)
    if commit:
        (work / "NOTE.md").write_text("a change\n")
        sh("add", "-A", cwd=work)
        sh("commit", "--quiet", "-m", "agent change", cwd=work)
    sh("push", "--quiet", "origin", f"HEAD:refs/heads/{branch}", cwd=work)
    return sh("rev-parse", "HEAD", cwd=work).strip()
