import asyncio
import os
import subprocess
import sys

import pytest

from agent_runner import workspace as ws
from agent_runner.harness import AdapterOutput
from agent_runner.harness.fake import (
    GUARD_MESSAGE,
    GUARDED_COMMAND,
    UNLISTED_COMMAND,
    FakeHarness,
)
from agent_runner.jobs import HarnessRefused, JobManager
from agent_runner.models import Failure, JobState
from agent_runner.trace import TraceEntry

from .conftest import (
    GIT_ENV,
    PATCHES,
    ScriptedHarness,
    finished,
    remote_branches,
    request,
    running,
    sh,
)


async def test_a_job_clones_applies_the_canned_patch_commits_and_pushes(
    manager, remote, settings, tmp_path
):
    await manager.start(request())
    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    result = state.result
    assert state.state == "done" and result.outcome == "done"
    assert result.branch == "agent/2-aaaaaaaa" and result.commit_count == 1
    assert {f.path for f in result.files_changed} >= {
        "src/acme/webhooks.py",
        "tests/test_webhooks.py",
        "docs/webhooks.md",
    }
    assert all(f.additions > 0 for f in result.files_changed)
    assert "canned patch for #2" in result.summary and result.usage.model == "fake"
    assert remote_branches(remote) == ["agent/2-aaaaaaaa", "main"]
    assert sh("rev-parse", "agent/2-aaaaaaaa", cwd=remote).strip() == result.commit_sha
    message = sh("log", "-1", "--format=%B", "agent/2-aaaaaaaa", cwd=remote)
    assert "Job-Id: run-2-aaaaaaaa-implement-1" in message
    # The published branch is a working package: its own tests pass.
    check = tmp_path / "check"
    sh("clone", "--quiet", "--branch", "agent/2-aaaaaaaa", str(remote), str(check))
    tests = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=check,
        capture_output=True,
        text=True,
        env={**GIT_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert tests.returncode == 0, tests.stdout
    # Workspace and publish directories are deleted, and only the result and its trace stay.
    assert sorted(p.name for p in (settings.jobs_dir / "run-2-aaaaaaaa-implement-1").iterdir()) == [
        "job.json",
        "trace.jsonl",
    ]


async def test_the_branch_is_created_from_the_base_when_absent(manager, remote):
    await manager.start(request())
    await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert sh("merge-base", "--is-ancestor", "main", "agent/2-aaaaaaaa", cwd=remote) == ""
    assert sh("rev-list", "--count", "main..agent/2-aaaaaaaa", cwd=remote).strip() == "1"


async def test_nothing_changed_is_no_changes_and_pushes_nothing(settings, remote):
    manager = JobManager(settings, ScriptedHarness())
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and result.failure.reason == "no_changes"
    assert result.commit_sha is None and result.files_changed == []
    assert remote_branches(remote) == ["main"]


async def test_rework_adds_one_commit_on_top_and_quotes_the_feedback(manager, remote):
    await manager.start(request())
    first = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result
    await manager.start(request("run-2-aaaaaaaa-implement-2", feedback="missing tests"))

    second = (await finished(manager, "run-2-aaaaaaaa-implement-2")).result

    assert (
        second.outcome == "done"
        and second.commit_count == 2
        and second.commit_sha != first.commit_sha
    )
    assert [f.path for f in second.files_changed] == ["agent-notes/rework-1.md"]
    assert "missing tests" in second.summary
    assert sh("rev-list", "--count", "main..agent/2-aaaaaaaa", cwd=remote).strip() == "2"
    assert "missing tests" in sh("show", "agent/2-aaaaaaaa:agent-notes/rework-1.md", cwd=remote)


async def test_an_extension_that_adds_nothing_is_done_with_the_existing_tip(settings, remote):
    first = JobManager(settings, FakeHarness(PATCHES))
    await first.start(request())
    tip = (await finished(first, "run-2-aaaaaaaa-implement-1")).result.commit_sha
    second = JobManager(settings, ScriptedHarness())
    await second.start(request("run-2-aaaaaaaa-implement-2"))

    result = (await finished(second, "run-2-aaaaaaaa-implement-2")).result

    assert (
        result.outcome == "done"
        and result.commit_sha == tip
        and result.commit_count == 1
        and result.files_changed == []
    )


async def test_a_retried_job_id_returns_the_stored_result_and_does_not_run_the_harness_again(
    settings,
):
    harness = ScriptedHarness(lambda inp: asyncio.sleep(0, AdapterOutput("done", "ok")))
    harness.script = None
    fake = FakeHarness(PATCHES)
    calls = []
    original = fake.run

    async def counting(inp):
        calls.append(1)
        return await original(inp)

    fake.run = counting
    manager = JobManager(settings, fake)
    await manager.start(request())
    first = await finished(manager, "run-2-aaaaaaaa-implement-1")

    again = await manager.start(request())

    assert again.state == "done" and again.result == first.result and len(calls) == 1


async def test_a_result_lost_after_the_push_is_rebuilt_from_the_branch_tip_without_running_the_harness(
    settings, remote
):
    fake = FakeHarness(PATCHES)
    calls = []
    original = fake.run

    async def counting(inp):
        calls.append(1)
        return await original(inp)

    fake.run = counting
    manager = JobManager(settings, fake)
    await manager.start(request())
    first = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result
    # The crash happened between the push and the stored result.
    (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "job.json").write_text(
        JobState(state="lost").model_dump_json()
    )

    await manager.start(request())
    again = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert len(calls) == 1
    assert (
        again.outcome == "done" and again.commit_sha == first.commit_sha and again.commit_count == 1
    )
    assert {f.path for f in again.files_changed} == {f.path for f in first.files_changed}


async def test_a_lost_job_with_no_push_runs_again_from_the_branch_tip(settings, remote):
    manager = JobManager(settings, FakeHarness(PATCHES))
    job = settings.jobs_dir / "run-2-aaaaaaaa-implement-1"
    job.mkdir(parents=True)
    (job / "job.json").write_text(JobState(state="lost").model_dump_json())
    (job / "workspace").mkdir()
    (job / "workspace" / "stale.txt").write_text("left over")

    await manager.start(request())
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done" and result.commit_count == 1
    assert "stale.txt" not in [f.path for f in result.files_changed]


async def test_the_harness_environment_and_workspace_hold_no_token_or_remote(settings, monkeypatch):
    monkeypatch.setenv("SFCT_GIT_TOKEN", "ghp_supersecret")
    monkeypatch.setenv("SFCT_INTEGRATION_KEY", "integration-secret")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-real")
    seen = {}

    async def script(inp):
        seen["env"] = dict(inp.env)
        seen["config"] = (inp.workspace / ".git" / "config").read_text()
        (inp.workspace / "new.txt").write_text("x")
        return AdapterOutput("done", "ok")

    secret = settings.__class__(**{**settings.__dict__, "git_token": "ghp_supersecret"})
    manager = JobManager(secret, ScriptedHarness(script))
    await manager.start(request())
    await finished(manager, "run-2-aaaaaaaa-implement-1")

    blob = " ".join([*seen["env"].keys(), *seen["env"].values()])
    assert (
        "ghp_supersecret" not in blob and "integration-secret" not in blob and "sk-real" not in blob
    )
    assert not {"SFCT_GIT_TOKEN", "SFCT_INTEGRATION_KEY"} & set(seen["env"])
    assert seen["env"]["ANTHROPIC_API_KEY"] == "placeholder"
    assert "remote" not in seen["config"] and "ghp_supersecret" not in seen["config"]


async def test_the_credential_is_passed_inline_and_never_written_to_the_publish_config(
    settings, monkeypatch
):
    recorded = []
    real_git = ws.git

    async def spying(args, cwd=None, creds=None, input_text=None):
        if args[0] == "push" and creds:
            recorded.append((creds.username, (cwd / ".git" / "config").read_text()))
        return await real_git(args, cwd=cwd, creds=creds, input_text=input_text)

    monkeypatch.setattr(ws, "git", spying)
    secret = settings.__class__(
        **{**settings.__dict__, "git_token": "ghp_supersecret", "git_username": "x-access-token"}
    )
    manager = JobManager(secret, FakeHarness(PATCHES))
    await manager.start(request())
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done"
    assert (
        recorded and recorded[0][0] == "x-access-token" and "ghp_supersecret" not in recorded[0][1]
    )


async def test_cancel_kills_the_harness_and_discards_the_workspace(settings, remote):
    started = asyncio.Event()
    cancelled = []

    async def forever(inp):
        started.set()
        try:
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            cancelled.append(True)
            raise

    manager = JobManager(settings, ScriptedHarness(forever))
    await manager.start(request())
    await started.wait()

    state = await manager.cancel("run-2-aaaaaaaa-implement-1")

    assert state.state == "cancelled" and cancelled == [True]
    assert not (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "workspace").exists()
    assert remote_branches(remote) == ["main"]


async def test_cancel_of_an_unknown_job_is_none(manager):
    assert await manager.cancel("nope") is None


async def test_a_job_whose_poller_goes_silent_is_killed_as_lost_and_pushes_nothing(
    settings, remote
):
    now = [1000.0]
    started = asyncio.Event()

    async def writes_then_hangs(inp):
        (inp.workspace / "wip.txt").write_text("not published")
        started.set()
        await asyncio.sleep(3600)

    manager = JobManager(settings, ScriptedHarness(writes_then_hangs), clock=lambda: now[0])
    await manager.start(request())
    await started.wait()
    now[0] += 299
    assert await manager.reap() == []
    now[0] += 2

    assert await manager.reap() == ["run-2-aaaaaaaa-implement-1"]
    assert manager.get("run-2-aaaaaaaa-implement-1").state == "lost"
    assert remote_branches(remote) == ["main"]
    # The directory stays for 24 hours so a person can look at it.
    assert (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "workspace" / "wip.txt").exists()


async def test_polling_keeps_a_job_alive(settings):
    now = [1000.0]
    started = asyncio.Event()

    async def hang(inp):
        started.set()
        await asyncio.sleep(3600)

    manager = JobManager(settings, ScriptedHarness(hang), clock=lambda: now[0])
    await manager.start(request())
    await started.wait()
    for _ in range(5):
        now[0] += 200
        manager.get("run-2-aaaaaaaa-implement-1")
        assert await manager.reap() == []
    await manager.cancel("run-2-aaaaaaaa-implement-1")


async def test_a_job_lost_after_spending_tokens_keeps_that_attempt_for_its_retry(settings, remote):
    """Metrics story 15 (#226): a retry starts the same job id again and wipes the lost attempt, so what it spent is kept."""
    job = settings.jobs_dir / "run-2-aaaaaaaa-implement-1"
    job.mkdir(parents=True)
    running_state = JobState(state="running", progress={"turns": 3, "tokens_so_far": 1200})
    (job / "job.json").write_text(running_state.model_dump_json())

    manager = JobManager(settings, FakeHarness(PATCHES))
    manager.recover()
    lost = manager.get("run-2-aaaaaaaa-implement-1")
    assert lost.state == "lost"
    assert [(a["attempt"], a["tokens"]) for a in lost.attempts] == [(1, 1200)]
    assert "restarted" in lost.attempts[0]["error"]

    await manager.start(request())
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done"
    assert [(a["attempt"], a["tokens"]) for a in result.attempts_usage] == [(1, 1200)]


async def test_a_job_that_runs_once_reports_no_earlier_attempts(manager, remote):
    await manager.start(request())
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.attempts_usage is None


async def test_a_running_job_when_the_runner_dies_is_lost_after_a_restart(settings):
    job = settings.jobs_dir / "j1"
    job.mkdir(parents=True)
    (job / "job.json").write_text(JobState(state="running").model_dump_json())

    JobManager(settings, FakeHarness(PATCHES)).recover()

    assert JobManager(settings, FakeHarness(PATCHES)).get("j1").state == "lost"


async def test_old_finished_jobs_are_pruned_and_lost_ones_keep_only_their_state(settings):
    old = settings.jobs_dir / "old-done"
    lost = settings.jobs_dir / "old-lost"
    for job, state in ((old, "done"), (lost, "lost")):
        (job / "workspace").mkdir(parents=True)
        (job / "job.json").write_text(JobState(state=state, updated_at=1.0).model_dump_json())

    JobManager(settings, FakeHarness(PATCHES)).recover()

    assert not old.exists()
    assert (lost / "job.json").exists() and not (lost / "workspace").exists()


async def test_a_harness_timeout_commits_the_work_in_progress_and_fails_with_timeout(
    settings, remote
):
    async def slow(inp):
        (inp.workspace / "partial.txt").write_text("half done")
        await asyncio.sleep(3600)

    manager = JobManager(settings, ScriptedHarness(slow))
    await manager.start(request(timeout_s=0.3))

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and result.failure.reason == "timeout"
    assert [f.path for f in result.files_changed] == ["partial.txt"] and result.commit_count == 1
    assert "agent/2-aaaaaaaa" in remote_branches(remote)


async def test_an_interrupted_job_keeps_its_outcome_and_pushes_its_changes(settings, remote):
    async def budget(inp):
        (inp.workspace / "wip.txt").write_text("partial")
        return AdapterOutput(
            "interrupted", "stopped", failure=Failure(reason="budget", message="allowance spent")
        )

    manager = JobManager(settings, ScriptedHarness(budget))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "interrupted" and result.failure.reason == "budget"
    assert result.commit_count == 1 and "agent/2-aaaaaaaa" in remote_branches(remote)


async def test_a_failed_harness_that_edited_files_still_pushes_them(settings, remote):
    async def broken(inp):
        (inp.workspace / "wip.txt").write_text("partial")
        return AdapterOutput(
            "failed", "oops", failure=Failure(reason="harness_error", message="crashed")
        )

    manager = JobManager(settings, ScriptedHarness(broken))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and result.failure.reason == "harness_error"
    assert "agent/2-aaaaaaaa" in remote_branches(remote)


async def test_a_crashing_harness_is_a_harness_error(settings):
    async def crash(inp):
        raise RuntimeError("boom")

    manager = JobManager(settings, ScriptedHarness(crash))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert (
        result.outcome == "failed"
        and result.failure.reason == "harness_error"
        and "boom" in result.failure.message
    )


async def test_a_symlink_in_the_workspace_is_rejected_and_nothing_is_published(settings, remote):
    async def plants(inp):
        os.symlink("/etc/passwd", inp.workspace / "link")
        (inp.workspace / "real.txt").write_text("x")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(plants))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert (
        result.outcome == "failed"
        and result.failure.reason == "harness_error"
        and "symlink" in result.failure.message
    )
    assert remote_branches(remote) == ["main"]


def track_symlink(remote, tmp_path, target="real.txt"):
    clone = tmp_path / "linker"
    sh("clone", str(remote), str(clone))
    os.symlink(target, clone / "tracked-link")
    sh("add", "-A", cwd=clone)
    sh("commit", "-m", "add link", cwd=clone)
    sh("push", "origin", "HEAD:main", cwd=clone)


async def test_an_untouched_tracked_symlink_does_not_block_the_job(settings, remote, tmp_path):
    track_symlink(remote, tmp_path)

    async def edits(inp):
        assert (inp.workspace / "tracked-link").is_symlink()
        (inp.workspace / "real.txt").write_text("x")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(edits))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done"
    assert [f.path for f in result.files_changed] == ["real.txt"]


async def test_a_retargeted_tracked_symlink_is_rejected(settings, remote, tmp_path):
    track_symlink(remote, tmp_path)

    async def retargets(inp):
        (inp.workspace / "tracked-link").unlink()
        os.symlink("/etc/passwd", inp.workspace / "tracked-link")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(retargets))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert (
        result.outcome == "failed"
        and result.failure.reason == "harness_error"
        and "symlink" in result.failure.message
    )
    assert remote_branches(remote) == ["main"]


async def test_a_tracked_symlink_replaced_by_a_file_is_published_as_a_file(
    settings, remote, tmp_path
):
    track_symlink(remote, tmp_path)

    async def replaces(inp):
        (inp.workspace / "tracked-link").unlink()
        (inp.workspace / "tracked-link").write_text("now a file")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(replaces))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done"
    assert sh("ls-tree", "agent/2-aaaaaaaa", "tracked-link", cwd=remote).startswith("100644")


async def test_a_special_file_in_the_workspace_is_rejected(settings, remote):
    async def plants(inp):
        os.mkfifo(inp.workspace / "pipe")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(plants))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert (
        result.outcome == "failed"
        and result.failure.reason == "harness_error"
        and "special file" in result.failure.message
    )
    assert remote_branches(remote) == ["main"]


async def test_a_hook_the_agent_plants_never_runs(settings, remote, tmp_path):
    marker = tmp_path / "hook-ran"

    async def plants(inp):
        hook = inp.workspace / ".git" / "hooks" / "pre-commit"
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
        (inp.workspace / ".git" / "config").write_text(
            f"[core]\n\thooksPath = {inp.workspace}/.git/hooks\n"
        )
        (inp.workspace / "real.txt").write_text("x")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(plants))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done" and not marker.exists()
    assert [f.path for f in result.files_changed] == ["real.txt"]


async def test_deletions_are_mirrored(settings, remote):
    async def deletes(inp):
        (inp.workspace / "docs" / "webhooks.md").unlink()
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(deletes))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert [(f.path, f.additions, f.deletions) for f in result.files_changed] == [
        ("docs/webhooks.md", 0, 3)
    ]


def reject_pushes(remote, message: str, tmp_path):
    counter = tmp_path / "pushes"
    hook = remote / "hooks" / "pre-receive"
    hook.write_text(f"#!/bin/sh\necho x >> {counter}\necho '{message}' >&2\nexit 1\n")
    hook.chmod(0o755)
    return counter


async def test_a_rejected_credential_is_not_retried_and_the_directory_is_kept(
    settings, remote, tmp_path, monkeypatch
):
    monkeypatch.setattr(ws, "PUSH_BACKOFF_S", (0.0, 0.0))
    counter = reject_pushes(remote, "remote: Invalid credentials", tmp_path)
    manager = JobManager(settings, FakeHarness(PATCHES))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and result.failure.reason == "git_failed"
    assert "Invalid credentials" in result.failure.message
    assert counter.read_text().count("x") == 1
    assert (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "publish").exists()


async def test_another_push_failure_is_tried_three_times(settings, remote, tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "PUSH_BACKOFF_S", (0.0, 0.0))
    counter = reject_pushes(remote, "remote: the server is busy", tmp_path)
    manager = JobManager(settings, FakeHarness(PATCHES))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.failure.reason == "git_failed" and counter.read_text().count("x") == 3


async def test_a_missing_base_branch_or_remote_is_git_failed_with_nothing_to_keep(
    settings, tmp_path
):
    broken = settings.__class__(
        **{**settings.__dict__, "git_clone_url": str(tmp_path / "nowhere.git")}
    )
    manager = JobManager(broken, FakeHarness(PATCHES))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and result.failure.reason == "git_failed"


async def test_two_jobs_for_one_run_do_not_share_a_directory(settings, remote):
    manager = JobManager(settings, FakeHarness(PATCHES))
    other = {"id": "3", "key": "#3", "title": "BILL-203: Add a currency field to the invoice model"}
    await manager.start(request())
    await manager.start(
        request("run-3-bbbbbbbb-implement-1", branch="agent/3-bbbbbbbb", ticket=other)
    )

    one = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result
    two = (await finished(manager, "run-3-bbbbbbbb-implement-1")).result

    assert one.outcome == two.outcome == "done"
    assert {f.path for f in two.files_changed} >= {"migrations/0002_add_invoice_currency.sql"}
    assert remote_branches(remote) == ["agent/2-aaaaaaaa", "agent/3-bbbbbbbb", "main"]


async def test_progress_is_reported_while_the_job_runs(settings):
    release = asyncio.Event()

    async def reports(inp):
        inp.progress({"turns": 2, "tokens_so_far": 10, "last_tool": "read_file"})
        await release.wait()
        (inp.workspace / "a.txt").write_text("a")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(reports))
    await manager.start(request())
    await running(manager, "run-2-aaaaaaaa-implement-1")
    for _ in range(100):
        progress = manager.get("run-2-aaaaaaaa-implement-1").progress
        if progress:
            break
        await asyncio.sleep(0.02)
    release.set()
    await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert progress == {"turns": 2, "tokens_so_far": 10, "last_tool": "read_file"}


async def test_the_trace_is_redacted_and_restarted_with_the_job(settings):
    secret = settings.__class__(**{**settings.__dict__, "git_token": "ghp_supersecretvalue"})
    runs = []

    async def script(inp):
        runs.append(1)
        seq = inp.trace(
            TraceEntry(
                kind="tool_call",
                tool="Bash",
                category="bash",
                summary="Bash: env",
                args={"command": "env"},
            )
        )
        inp.trace(
            TraceEntry(
                kind="tool_result",
                tool="Bash",
                result="SFCT_GIT_TOKEN=ghp_supersecretvalue",
                ok=True,
                ref=seq,
            )
        )
        (inp.workspace / "x.txt").write_text(str(len(runs)))
        return AdapterOutput("done", "ok", turns=2)

    manager = JobManager(secret, ScriptedHarness(script), environ={})
    await manager.start(request())
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    entries = manager.trace("run-2-aaaaaaaa-implement-1")
    assert (
        "ghp_supersecretvalue" not in " ".join(e.result or "" for e in entries)
        and "SFCT_GIT_TOKEN=***" in entries[1].result
    )
    assert (result.turns, result.tool_calls) == (2, 1)
    assert result.tool_use["calls"] == {"Bash": 1} and result.tool_use["refused_partial"] is True
    # A lost job that runs again starts a fresh trace, not one appended to the old run's.
    (secret.jobs_dir / "run-2-aaaaaaaa-implement-1" / "job.json").write_text(
        JobState(state="lost").model_dump_json()
    )
    await manager.start(request())
    await finished(manager, "run-2-aaaaaaaa-implement-1")
    assert [e.seq for e in manager.trace("run-2-aaaaaaaa-implement-1")] == [1, 2]
    assert manager.trace("nope") is None


async def test_a_refusing_manager_starts_no_job_and_never_calls_the_harness(settings):
    harness = ScriptedHarness()
    manager = JobManager(settings, harness, environ={"ANTHROPIC_API_KEY": "sk-ant-api03-real"})

    with pytest.raises(HarnessRefused, match="ANTHROPIC_API_KEY"):
        await manager.start(request())

    assert harness.inputs == [] and not settings.jobs_dir.exists()


async def test_the_harness_runs_as_the_configured_user_and_owns_its_workspace(
    settings, monkeypatch
):
    chowned = []
    monkeypatch.setattr(
        ws, "chown_tree", lambda root, uid, gid: chowned.append((root.name, uid, gid))
    )
    seen = {}

    async def script(inp):
        seen["run_as"] = inp.run_as
        return AdapterOutput("done", "ok")

    configured = settings.__class__(
        **{**settings.__dict__, "harness_uid": 10002, "harness_gid": None}
    )
    manager = JobManager(configured, ScriptedHarness(script), environ={})
    await manager.start(request())
    await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert seen["run_as"] == (10002, 10002) and chowned == [("workspace", 10002, 10002)]


async def test_with_a_gateway_the_harness_is_pointed_at_it_under_the_run_and_told_the_job(settings):
    seen = {}

    async def script(inp):
        seen.update(base_url=inp.base_url, via=inp.via_gateway, env=dict(inp.env))
        (inp.workspace / "new.txt").write_text("x")
        return AdapterOutput("done", "ok")

    gated = settings.__class__(
        **{**settings.__dict__, "inference_url": "http://inference-gateway:8400"}
    )
    manager = JobManager(gated, ScriptedHarness(script))
    await manager.start(request())
    await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert seen["via"] is True
    assert seen["base_url"] == "http://inference-gateway:8400/run/run-2-aaaaaaaa"
    assert seen["env"]["ANTHROPIC_CUSTOM_HEADERS"] == "X-Job-Id: run-2-aaaaaaaa-implement-1"


class FakeSecrets:
    def __init__(self, value: str | None = "sk-ant-oat01-test") -> None:
        self.value, self.redeemed = value, []

    async def redeem(self, handle: str) -> str | None:
        self.redeemed.append(handle)
        return self.value


def request_with_handle(**over):
    return request().model_copy(update={"secret_handle": "h-1", "claude_model": "opus", **over})


async def test_run_token_reaches_the_harness_input_but_not_its_env(settings):
    harness = ScriptedHarness()
    secrets = FakeSecrets()
    manager = JobManager(settings, harness, secrets=secrets)
    await manager.start(request_with_handle())

    await finished(manager, "run-2-aaaaaaaa-implement-1")

    (inp,) = harness.inputs
    assert inp.run_token == "sk-ant-oat01-test" and inp.claude_model == "opus"
    assert "sk-ant-oat01-test" not in inp.env.values()
    assert secrets.redeemed == ["h-1"]


async def test_a_job_without_a_handle_redeems_nothing(settings):
    harness = ScriptedHarness()
    secrets = FakeSecrets()
    manager = JobManager(settings, harness, secrets=secrets)
    await manager.start(request())

    await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert harness.inputs[0].run_token is None and secrets.redeemed == []


async def test_spent_handle_fails_the_job_with_harness_error(settings):
    harness = ScriptedHarness()
    manager = JobManager(settings, harness, secrets=FakeSecrets(None))
    await manager.start(request_with_handle())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and result.failure.reason == "harness_error"
    assert result.failure.message == "the run token handle was spent or expired"
    assert harness.inputs == []


async def test_run_token_is_redacted_from_the_trace(settings):
    async def script(inp):
        inp.trace(
            TraceEntry(kind="tool_result", tool="Bash", result=f"got {inp.run_token}", ok=True)
        )
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets())
    await manager.start(request_with_handle())

    await finished(manager, "run-2-aaaaaaaa-implement-1")

    trace = (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "trace.jsonl").read_text()
    assert "sk-ant-oat01-test" not in trace and "got ***" in trace


def test_harness_env_forwards_neither_the_integration_key_nor_the_wrapper_url(tmp_path):
    from agent_runner.env import harness_env
    from providers.model import resolve_model

    environ = {
        "PATH": "/usr/bin",
        "SFCT_INTEGRATION_KEY": "integration-key-value",
        "SFCT_WRAPPER_URL": "http://wrapper:8100",
    }
    for inference_url in ("", "http://gateway:8400"):
        env = harness_env(
            resolve_model("mock/fixed"), tmp_path / "ws", environ, inference_url=inference_url
        )
        assert not any("integration-key-value" in v or "wrapper" in v for v in env.values())
        assert not any(k.startswith("SFCT_") for k in env)


async def test_run_token_is_redacted_from_the_job_result(settings):
    token = "sk-ant-oat01-test"

    async def script(inp):
        return AdapterOutput(
            "needs_input",
            f"summary {token}",
            questions=[{"id": "q1", "text": f"is {token} ok?"}],
            failure=Failure(reason="harness_error", message=f"bad {token}"),
            log_tail=f"log {token}",
        )

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets(token))
    await manager.start(request_with_handle())

    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert token not in state.model_dump_json()
    assert state.result.questions == [{"id": "q1", "text": "is *** ok?"}]


async def test_a_handle_without_a_secrets_client_fails_clearly(settings):
    manager = JobManager(settings, ScriptedHarness())
    await manager.start(request_with_handle())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.failure.message == "redeeming is not configured"


async def test_a_redeem_error_fails_the_job_and_logs_neither_handle_nor_token(settings, caplog):
    class Broken:
        async def redeem(self, handle):
            raise RuntimeError(f"boom {handle} sk-ant-oat01-test")

    manager = JobManager(settings, ScriptedHarness(), secrets=Broken())
    await manager.start(request_with_handle(secret_handle="handle-xyz"))

    with caplog.at_level("DEBUG"):
        result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.failure.message == "the run token could not be redeemed"
    assert "handle-xyz" not in caplog.text and "sk-ant-oat01-test" not in caplog.text
    assert "handle-xyz" not in result.model_dump_json()


def test_adapter_input_repr_hides_the_run_token(tmp_path):
    from agent_runner.harness import AdapterInput, Limits, Task

    inp = AdapterInput(
        tmp_path,
        Task({}, "", None, None, False, 0),
        Limits(1, 1),
        "m",
        "u",
        print,
        run_token="sk-ant-oat-x",
    )

    assert "sk-ant-oat-x" not in repr(inp)


async def test_run_token_is_scrubbed_from_every_field_of_a_saved_result(settings):
    # A shape the global sk-ant- pattern does not match, so only the per-job redactor can catch it.
    token = "tok-9f3a-not-a-known-shape-123456"

    async def script(inp):
        (inp.workspace / f"leak-{token}.txt").write_text("x")
        return AdapterOutput("done", "ok")

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets(token))
    await manager.start(request_with_handle())

    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result.files_changed and token not in state.model_dump_json()
    assert token not in (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "job.json").read_text()


async def test_run_token_is_scrubbed_from_the_runner_crash_message(settings, monkeypatch):
    token = "tok-9f3a-not-a-known-shape-123456"

    def boom(*args, **kwargs):
        raise RuntimeError(f"mirror failed on {token}")

    monkeypatch.setattr(ws, "mirror", boom)
    manager = JobManager(settings, ScriptedHarness(), secrets=FakeSecrets(token))
    await manager.start(request_with_handle())

    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result.failure.message.startswith("the runner failed:")
    assert token not in state.model_dump_json()


async def test_a_scrub_failure_ends_the_job_failed_and_drops_the_token(settings, monkeypatch):
    def boom(self, result, run_token):
        raise RuntimeError("scrub broke")

    monkeypatch.setattr(JobManager, "_scrubbed", boom)
    manager = JobManager(settings, ScriptedHarness(), secrets=FakeSecrets("tok-9f3a-123456789"))
    await manager.start(request_with_handle())

    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.state == "done" and state.result.outcome == "failed"
    assert "scrub" in state.result.failure.message and "scrub broke" not in state.model_dump_json()
    assert not manager._job_tokens


async def test_a_cancelled_job_leaves_no_run_token_in_memory(settings):
    started = asyncio.Event()

    async def script(inp):
        started.set()
        await asyncio.sleep(60)

    manager = JobManager(settings, ScriptedHarness(script), secrets=FakeSecrets())
    await manager.start(request_with_handle())
    await asyncio.wait_for(started.wait(), 10)
    assert manager._job_tokens == {"run-2-aaaaaaaa-implement-1": "sk-ant-oat01-test"}

    await manager.cancel("run-2-aaaaaaaa-implement-1")

    assert manager._job_tokens == {}


def test_scrub_redacts_dict_keys():
    from agent_runner.jobs import _scrub_value

    assert _scrub_value(
        {"tok-secret-12345": ["tok-secret-12345"]}, lambda s: s.replace("tok-secret-12345", "***")
    ) == {"***": ["***"]}


def leaking(text: str):
    async def script(inp):
        (inp.workspace / "notes.txt").write_text(f"found in the environment: {text}\n")
        return AdapterOutput("done", "wrote a note")

    return script


async def test_a_run_token_written_into_a_file_fails_the_job_before_any_commit_or_push(
    settings, remote
):
    token = "sk-ant-oat01-secretvalue1234"
    manager = JobManager(settings, ScriptedHarness(leaking(token)), secrets=FakeSecrets(token))
    await manager.start(request_with_handle())

    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    result = state.result
    assert result.outcome == "failed" and result.failure.reason == "harness_error"
    assert "staged content holds a secret value of this run" in result.failure.message
    assert "nothing was committed or pushed" in result.failure.message
    assert result.commit_sha is None
    assert remote_branches(remote) == ["main"]
    stored = (settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "job.json").read_text()
    trace_file = settings.jobs_dir / "run-2-aaaaaaaa-implement-1" / "trace.jsonl"
    trace = trace_file.read_text() if trace_file.exists() else ""
    assert token not in stored and token not in result.model_dump_json() and token not in trace


async def test_an_anthropic_key_pattern_is_refused_even_when_it_is_not_this_jobs_token(
    settings, remote
):
    manager = JobManager(settings, ScriptedHarness(leaking("sk-ant-api03-abcdefghij12345")))
    await manager.start(request())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "failed" and "an Anthropic key" in result.failure.message
    assert remote_branches(remote) == ["main"]


async def test_a_job_with_a_token_and_clean_content_still_pushes(settings, remote):
    manager = JobManager(
        settings, ScriptedHarness(leaking("nothing secret here")), secrets=FakeSecrets()
    )
    await manager.start(request_with_handle())

    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done" and remote_branches(remote) == ["agent/2-aaaaaaaa", "main"]


async def test_the_build_the_harness_reports_is_on_the_job_result(settings, remote):
    build = {"layer": "agent-lab", "commit": "c" * 40, "inventory": {}}

    async def script(inp):
        return AdapterOutput("done", "did nothing", workspace=build)

    manager = JobManager(settings, ScriptedHarness(script))
    await manager.start(request())
    state = await finished(manager, "run-2-aaaaaaaa-implement-1")

    assert state.result.workspace == build


async def test_a_refused_job_returns_each_rules_command_and_message_with_its_result(manager):
    """Story #194: the workspace events log needs each refusal's rule, command and message from the job."""
    ticket = {"id": "2", "key": "#2", "title": "HOOK-102", "labels": ["sim:refusal"]}
    await manager.start(request(ticket=ticket))
    result = (await finished(manager, "run-2-aaaaaaaa-implement-1")).result

    assert result.outcome == "done"
    assert result.refusal_examples == [
        {
            "rule": "guard:--no-preserve-root",
            "input": GUARDED_COMMAND,
            "message": GUARD_MESSAGE,
        },
        {
            "rule": "allow:Bash(npm)",
            "input": UNLISTED_COMMAND,
            "message": "Permission to use Bash has been denied.",
        },
    ]
    assert result.tool_use["refused"] == {"guard:--no-preserve-root": 1, "allow:Bash(npm)": 1}
