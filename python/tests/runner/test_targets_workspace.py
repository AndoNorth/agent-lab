"""Run targets in the runner: a sparse workspace for a working directory, and a clone from a mirror."""

import subprocess
from pathlib import Path

import pytest

import targets
from agent_runner import workspace as ws
from agent_runner.models import Repo

G = ["git", "-c", "user.name=t", "-c", "user.email=t@t"]


def run(*args, cwd):
    subprocess.run([*G, *args], cwd=cwd, check=True, capture_output=True)


def make_remote(path: Path) -> Path:
    """A bare 'remote' with main holding a small monorepo layout."""
    work = path / "seed"
    work.mkdir(parents=True)
    run("init", "-q", "-b", "main", cwd=work)
    for rel in (
        "README.md",
        "go.mod",
        "ui/package.json",
        "ui/app/main.ts",
        "internal/svc/a.go",
        "docs/x.md",
    ):
        (work / rel).parent.mkdir(parents=True, exist_ok=True)
        (work / rel).write_text(rel)
    run("add", "-A", cwd=work)
    run("commit", "-q", "-m", "seed", cwd=work)
    bare = path / "remote.git"
    run("clone", "-q", "--bare", str(work), str(bare), cwd=path)
    return bare


async def test_workdir_workspace_is_sparse_and_keeps_root_files_and_parent_files(tmp_path):
    remote = make_remote(tmp_path)
    publish, workspace = tmp_path / "publish", tmp_path / "workspace"
    await ws.clone_branch(str(remote), "main", "agent/t-1", publish, None)

    await ws.make_workspace(publish, workspace, "ui/app")

    present = {
        p.relative_to(workspace).as_posix()
        for p in workspace.rglob("*")
        if p.is_file() and ".git" not in p.parts
    }
    assert present == {"README.md", "go.mod", "ui/package.json", "ui/app/main.ts"}


async def test_no_workdir_workspace_is_the_whole_repo(tmp_path):
    remote = make_remote(tmp_path)
    publish, workspace = tmp_path / "publish", tmp_path / "workspace"
    await ws.clone_branch(str(remote), "main", "agent/t-1", publish, None)

    await ws.make_workspace(publish, workspace)

    assert (workspace / "internal/svc/a.go").exists() and (workspace / "docs/x.md").exists()


async def test_mirror_back_deletes_only_inside_the_scope(tmp_path):
    remote = make_remote(tmp_path)
    publish, workspace = tmp_path / "publish", tmp_path / "workspace"
    await ws.clone_branch(str(remote), "main", "agent/t-1", publish, None)
    await ws.make_workspace(publish, workspace, "ui/app")
    (workspace / "ui/app/main.ts").write_text("changed")
    (workspace / "ui/app/new.ts").write_text("new")

    ws.mirror(workspace, publish, "ui/app")

    assert (publish / "ui/app/main.ts").read_text() == "changed"
    assert (publish / "ui/app/new.ts").exists()
    # Outside the sparse scope nothing is absent from the workspace by the agent's doing, so nothing is deleted.
    assert (publish / "internal/svc/a.go").exists() and (publish / "docs/x.md").exists()


@pytest.mark.parametrize(
    "rel,workdir,expected",
    [
        ("README.md", "ui/app", True),
        ("ui/package.json", "ui/app", True),
        ("ui/app/x/y.ts", "ui/app", True),
        ("ui/other/y.ts", "ui/app", False),
        ("internal/a.go", "ui", False),
        ("anything/at/all", "", True),
    ],
)
def test_in_scope(rel, workdir, expected):
    assert ws.in_scope(rel, workdir) is expected


async def test_clone_from_a_mirror_then_pushes_and_fetches_through_the_real_remote(tmp_path):
    remote = make_remote(tmp_path)
    mirror = tmp_path / "mirror.git"
    run("clone", "-q", "--mirror", str(remote), str(mirror), cwd=tmp_path)
    # The real remote moves on after the mirror was synced.
    other = tmp_path / "other"
    run("clone", "-q", str(remote), str(other), cwd=tmp_path)
    (other / "NEW.md").write_text("later")
    run("add", "-A", cwd=other)
    run("commit", "-q", "-m", "later", cwd=other)
    run("push", "-q", "origin", "main", cwd=other)
    publish = tmp_path / "publish"

    await ws.clone_branch(str(mirror), "main", "agent/t-1", publish, None, upstream=str(remote))

    assert (publish / "NEW.md").exists(), (
        "the base is fetched from the real remote, not taken from the stale mirror"
    )
    origin = subprocess.run(
        ["git", "remote", "get-url", "origin"], cwd=publish, capture_output=True, text=True
    ).stdout.strip()
    assert origin == str(remote)


async def test_a_rework_round_finds_the_branch_an_earlier_round_pushed(tmp_path):
    remote = make_remote(tmp_path)
    mirror = tmp_path / "mirror.git"
    run("clone", "-q", "--mirror", str(remote), str(mirror), cwd=tmp_path)
    first = tmp_path / "first"
    await ws.clone_branch(str(remote), "main", "agent/t-1", first, None)
    (first / "round1.txt").write_text("1")
    run("add", "-A", cwd=first)
    run("commit", "-q", "-m", "round 1", cwd=first)
    run("push", "-q", "origin", "HEAD:refs/heads/agent/t-1", cwd=first)
    second = tmp_path / "second"

    ahead = await ws.clone_branch(
        str(mirror), "main", "agent/t-1", second, None, upstream=str(remote)
    )

    assert ahead == 1 and (second / "round1.txt").exists()


def test_repo_model_validates_target_and_workdir():
    assert (
        Repo(base="main", branch="agent/a-1", target="syntrix-code", workdir="ui//app").workdir
        == "ui/app"
    )
    for bad in ({"target": "Bad Id"}, {"workdir": "../x"}, {"workdir": "/etc"}):
        with pytest.raises(ValueError):
            Repo(base="main", branch="agent/a-1", **bad)


def test_missing_workdir_in_the_checkout_is_refused(tmp_path):
    (tmp_path / "ui").mkdir()
    with pytest.raises(targets.TargetError):
        targets.resolve_workdir(tmp_path, "nope")
