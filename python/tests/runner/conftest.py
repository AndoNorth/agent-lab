import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest

from agent_runner.artifacts import ArtifactStore
from agent_runner.config import Settings
from agent_runner.harness import AdapterInput, AdapterOutput
from agent_runner.harness.fake import FakeHarness
from agent_runner.jobs import JobManager
from agent_runner.models import JobRequest

ROOT = Path(__file__).resolve().parents[3]
SEEDS = ROOT / "seeds"
SANDBOX = SEEDS / "sandbox-package"
PATCHES = SEEDS / "canned-patches"
GIT_ENV = {
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
    "PATH": "/usr/bin:/bin:/usr/local/bin",
}


def sh(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        env=GIT_ENV,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


@pytest.fixture
def remote(tmp_path) -> Path:
    """A bare repo whose main branch holds the sandbox package, standing in for GitHub or the mock git remote."""
    bare = tmp_path / "remote.git"
    seed = tmp_path / "seed"
    shutil.copytree(SANDBOX, seed, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    sh("init", "--bare", "-b", "main", str(bare))
    sh("init", "-b", "main", cwd=seed)
    sh("add", "-A", cwd=seed)
    sh("commit", "-m", "seed", cwd=seed)
    sh("push", str(bare), "main", cwd=seed)
    return bare


@pytest.fixture
def store(tmp_path) -> ArtifactStore:
    return ArtifactStore(tmp_path / "artifacts")


@pytest.fixture
def sha(remote) -> str:
    """The commit a shape or investigate job is pinned to."""
    return sh("rev-parse", "main", cwd=remote).strip()


@pytest.fixture
def settings(tmp_path, remote) -> Settings:
    return Settings(
        jobs_dir=tmp_path / "jobs",
        git_clone_url=str(remote),
        git_username="x-access-token",
        git_token="",
        harness="fake",
        model_implement="mock/fixed",
        canned_patch_dir=PATCHES,
        poller_grace_s=300,
        max_jobs=2,
        retention_s=24 * 3600,
    )


def request(
    job_id="run-2-aaaaaaaa-implement-1",
    *,
    branch="agent/2-aaaaaaaa",
    ticket=None,
    feedback=None,
    timeout_s=30.0,
) -> JobRequest:
    ticket = ticket or {
        "id": "2",
        "key": "#2",
        "title": "HOOK-102: Sign webhook payloads with HMAC-SHA256",
    }
    return JobRequest.model_validate(
        {
            "job_id": job_id,
            "run_id": "run-2-aaaaaaaa",
            "repo": {"base": "main", "branch": branch},
            "ticket": ticket,
            "plan_md": "## Plan\n1. Do it",
            "feedback": feedback,
            "allow_questions": False,
            "limits": {"max_tokens": 20_000, "timeout_s": timeout_s},
        }
    )


async def finished(manager: JobManager, job_id: str, timeout_s: float = 20.0):
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        state = manager.get(job_id)
        if state is not None and state.state not in ("queued", "running"):
            return state
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError(f"job never finished, last state {state}")
        await asyncio.sleep(0.02)


async def running(manager: JobManager, job_id: str):
    for _ in range(500):
        state = manager.get(job_id)
        if state is not None and state.state == "running":
            return state
        await asyncio.sleep(0.02)
    raise AssertionError("job never started running")


class ScriptedHarness:
    """A harness for tests: runs `script(inp)` and records every input it was given."""

    def __init__(self, script=None) -> None:
        self.script = script
        self.inputs: list[AdapterInput] = []

    async def run(self, inp: AdapterInput) -> AdapterOutput:
        self.inputs.append(inp)
        if self.script is None:
            return AdapterOutput("done", "did nothing")
        return await self.script(inp)


def write_out(inp: AdapterInput, files: dict[str, str]) -> None:
    """What a session does with the Write tool: puts files into the folder its task allows."""
    for name, text in files.items():
        (inp.workspace / inp.task.out_dir / name).write_text(text)


@pytest.fixture
def manager(settings) -> JobManager:
    return JobManager(settings, FakeHarness(PATCHES))


def remote_branches(remote: Path) -> list[str]:
    return sorted(
        line.split()[-1].removeprefix("refs/heads/")
        for line in sh("ls-remote", "--heads", str(remote)).splitlines()
    )


def remote_log(remote: Path, ref: str) -> list[str]:
    return sh("log", "--format=%H%x00%B", ref, cwd=remote).strip().split("\n")
