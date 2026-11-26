import os
import shutil
import time

import pytest
from fastapi.testclient import TestClient

from agent_runner.api import create_app
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager

from .conftest import PATCHES, sh

REGISTRY = """
default: mono
targets:
  - {id: mono, name: Mono, kind: real, project: g/mono, mirror: mono, base: main}
  - {id: nomirror, name: No mirror, kind: real, project: g/none}
  - {id: absent, name: Absent, kind: real, project: g/a, mirror: absent, base: main}
"""
RUN = "run-STX-1-aaaaaaaa"


@pytest.fixture
def mirrors(tmp_path, remote, monkeypatch):
    file = tmp_path / "targets.yaml"
    file.write_text(REGISTRY)
    monkeypatch.setenv("AIATM_TARGETS_FILE", str(file))
    root = tmp_path / "mirrors"
    root.mkdir()
    sh("clone", "--mirror", str(remote), str(root / "mono.git"))
    (root / ".last-sync").touch()
    return root


@pytest.fixture
def client(settings, mirrors):
    app = create_app(JobManager(settings, FakeHarness(PATCHES)), mirror_root=mirrors)
    with TestClient(app) as client:
        yield client


def pin(client, target="mono", max_age_h=24):
    return client.post("/prepare", json={"run_id": RUN, "target": target, "max_age_h": max_age_h})


def test_a_fresh_mirror_pins_the_commit_on_its_base_branch(client, mirrors):
    expected = sh("rev-parse", "main", cwd=mirrors / "mono.git").strip()

    body = pin(client).json()

    assert body["base_sha"] == expected and body["ref"] == "refs/heads/main"
    assert body["age_h"] < 0.1 and body["synced_at"].endswith("+00:00")


def test_the_pin_follows_the_mirror_when_it_moves(client, mirrors, remote, tmp_path):
    before = pin(client).json()["base_sha"]
    work = tmp_path / "work"
    sh("clone", str(remote), str(work))
    (work / "new.txt").write_text("x")
    sh("add", "new.txt", cwd=work)
    sh("commit", "-m", "next", cwd=work)
    sh("push", "origin", "HEAD:main", cwd=work)
    sh("fetch", "origin", "+refs/heads/*:refs/heads/*", cwd=mirrors / "mono.git")

    assert pin(client).json()["base_sha"] != before


def test_a_stale_sync_is_refused_with_the_sync_instruction(client, mirrors):
    old = time.time() - 30 * 3600
    os.utime(mirrors / ".last-sync", (old, old))

    response = pin(client)

    assert response.status_code == 409 and response.json()["error"] == "mirror_stale"
    assert "30 hours old" in response.json()["message"]
    assert "Run the mirror sync" in response.json()["message"]
    assert pin(client, max_age_h=48).status_code == 200


def test_a_mirror_that_was_never_synced_is_refused(client, mirrors):
    (mirrors / ".last-sync").unlink()

    response = pin(client)

    assert response.status_code == 409 and "never been synced" in response.json()["message"]


def test_a_missing_mirror_is_refused(client):
    response = pin(client, "absent")

    assert response.status_code == 409 and response.json()["error"] == "mirror_missing"


def test_a_target_with_no_mirror_is_skipped_and_an_unknown_target_is_a_400(client):
    assert "no mirror" in pin(client, "nomirror").json()["skipped"]
    assert pin(client, "nope").status_code == 400


def test_a_branch_the_mirror_does_not_have_is_unreadable(client, mirrors, monkeypatch, tmp_path):
    shutil.rmtree(mirrors / "mono.git" / "refs" / "heads")
    (mirrors / "mono.git" / "refs" / "heads").mkdir()
    (mirrors / "mono.git" / "packed-refs").write_text("")

    response = pin(client)

    assert response.status_code == 409 and response.json()["error"] == "mirror_unreadable"


def test_the_request_is_checked(client):
    assert client.post("/prepare", json={"run_id": "../x", "target": "mono"}).status_code == 400
    assert pin(client, max_age_h=0).status_code == 400
