"""scripts/seed-sandbox.sh against the mock GitLab project, with a bare git repo as its remote."""

import os
import socket
import subprocess
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from mock_apis.app import create_app

ROOT = Path(__file__).resolve().parents[3]
PROJECT = "mock/sandbox"


@pytest.fixture
def mock_gitlab(tmp_path, monkeypatch):
    bare = tmp_path / "sandbox.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    monkeypatch.setenv("AIATM_MOCK_GITLAB_REPO", str(bare))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    app = create_app(str(tmp_path / "mock.db"))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    while not server.started:
        time.sleep(0.05)
    yield {"url": f"http://127.0.0.1:{port}/gitlab", "bare": bare, "app": app}
    server.should_exit = True
    thread.join(timeout=5)


def seed(mock, **env):
    full = {
        **os.environ,
        "AIATM_CODEHOST_BACKEND": "gitlab",
        "GITLAB_URL": mock["url"],
        "GITLAB_PROJECT": PROJECT,
        "AIATM_GIT_CLONE_URL": str(mock["bare"]),
        "AIATM_GIT_TOKEN": "glpat-dummy-token",
        **env,
    }
    return subprocess.run(
        [str(ROOT / "scripts/seed-sandbox.sh")], env=full, capture_output=True, text=True
    )


def test_an_empty_project_gets_the_first_commit_and_a_protected_default_branch(mock_gitlab):
    done = seed(mock_gitlab)

    assert done.returncode == 0, done.stderr
    assert "done: 2 created, 0 already there" in done.stdout
    files = subprocess.run(
        ["git", "--git-dir", str(mock_gitlab["bare"]), "ls-tree", "-r", "--name-only", "main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    assert "pyproject.toml" in files
    main = mock_gitlab["app"].state.gitlab_protected["main"]
    assert [lv["access_level"] for lv in main["push_access_levels"]] == [0]
    assert main["allow_force_push"] is False


def test_a_second_run_changes_nothing(mock_gitlab):
    seed(mock_gitlab)
    head = subprocess.run(
        ["git", "--git-dir", str(mock_gitlab["bare"]), "rev-parse", "main"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    done = seed(mock_gitlab)

    assert done.returncode == 0, done.stderr
    assert "done: 0 created, 2 already there" in done.stdout
    assert (
        head
        == subprocess.run(
            ["git", "--git-dir", str(mock_gitlab["bare"]), "rev-parse", "main"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )


def test_a_branch_that_lets_someone_push_is_protected_again(mock_gitlab):
    seed(mock_gitlab)
    mock_gitlab["app"].state.gitlab_protected["main"]["push_access_levels"][0]["access_level"] = 40

    done = seed(mock_gitlab)

    assert done.returncode == 0, done.stderr
    assert "done: 1 created, 1 already there" in done.stdout
    main = mock_gitlab["app"].state.gitlab_protected["main"]
    assert [lv["access_level"] for lv in main["push_access_levels"]] == [0]


def test_another_project_is_never_written(mock_gitlab):
    done = seed(mock_gitlab, GITLAB_PROJECT="mock/other")

    assert done.returncode == 1
    assert "cannot see mock/other (HTTP 404)" in done.stderr
    assert not mock_gitlab["app"].state.gitlab_protected
    assert (
        subprocess.run(
            ["git", "--git-dir", str(mock_gitlab["bare"]), "rev-parse", "-q", "--verify", "main"]
        ).returncode
        != 0
    )


def test_a_backend_with_nothing_to_seed_is_refused(mock_gitlab):
    done = seed(mock_gitlab, AIATM_CODEHOST_BACKEND="local")

    assert done.returncode == 1
    assert "nothing to seed" in done.stderr
