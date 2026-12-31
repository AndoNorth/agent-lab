import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from agent_runner.harness import AdapterInput, HarnessUnavailable, Limits, Task, resolve_harness
from agent_runner.harness.fake import FakeHarness

from .conftest import GIT_ENV, PATCHES, SANDBOX, sh


def fresh_workspace(tmp_path) -> Path:
    work = tmp_path / "ws"
    shutil.copytree(SANDBOX, work, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    sh("init", "-b", "main", cwd=work)
    sh("add", "-A", cwd=work)
    sh("commit", "-m", "seed", cwd=work)
    return work


def adapter_input(work: Path, ticket: dict, branch_commits=0, feedback=None) -> AdapterInput:
    return AdapterInput(
        work,
        Task(ticket, "## Plan", feedback, None, False, branch_commits),
        Limits(1000, 60),
        "mock/fixed",
        "http://x",
        lambda p: None,
    )


async def test_fake_finds_the_patch_by_the_key_in_the_title_and_reports_no_model_usage(tmp_path):
    work = fresh_workspace(tmp_path)

    out = await FakeHarness(PATCHES).run(
        adapter_input(work, {"id": "12", "key": "#12", "title": "BUG-403: Login page returns 500"})
    )

    assert out.outcome == "done" and "BUG-403" not in out.summary and "#12" in out.summary
    assert out.usage.model == "fake" and out.usage.input_tokens == out.usage.output_tokens == 0
    assert "+_EMAIL" in sh("diff", cwd=work)


async def test_fake_prefers_a_patch_named_by_the_ticket_id(tmp_path):
    patches = tmp_path / "patches"
    patches.mkdir()
    shutil.copy(PATCHES / "BUG-403.patch", patches / "fix-plus.patch")
    work = fresh_workspace(tmp_path)

    out = await FakeHarness(patches).run(
        adapter_input(work, {"id": "fix-plus", "title": "anything"})
    )

    assert out.outcome == "done" and "[A-Za-z0-9._+-]" in (work / "src/acme/auth.py").read_text()


async def test_fake_without_a_patch_writes_a_plan_note(tmp_path):
    work = fresh_workspace(tmp_path)

    out = await FakeHarness(PATCHES).run(
        adapter_input(work, {"id": "9", "key": "#9", "title": "No key here"})
    )

    assert out.outcome == "done" and "No canned patch" in out.summary
    assert (work / "agent-notes" / "9.md").read_text().startswith("# No key here")


async def test_fake_rework_adds_a_note_that_quotes_the_feedback(tmp_path):
    work = fresh_workspace(tmp_path)

    out = await FakeHarness(PATCHES).run(
        adapter_input(
            work, {"id": "2", "title": "HOOK-102: x"}, branch_commits=1, feedback="missing tests"
        )
    )

    assert "missing tests" in out.summary
    assert "missing tests" in (work / "agent-notes" / "rework-1.md").read_text()
    assert not (work / "src/acme/webhooks.py").read_text().count("hmac")


async def test_fake_reports_a_patch_that_does_not_apply(tmp_path):
    work = fresh_workspace(tmp_path)
    (work / "src/acme/auth.py").write_text("changed\n")

    out = await FakeHarness(PATCHES).run(adapter_input(work, {"id": "2", "title": "BUG-403: x"}))

    assert (
        out.outcome == "failed"
        and out.failure.reason == "harness_error"
        and "does not apply" in out.failure.message
    )


@pytest.mark.parametrize("key", sorted(p.stem for p in PATCHES.glob("*.patch")))
def test_every_canned_patch_applies_to_the_sandbox_package_and_leaves_its_tests_passing(
    tmp_path, key
):
    work = tmp_path / "pkg"
    shutil.copytree(SANDBOX, work, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    subprocess.run(
        ["git", "apply", str(PATCHES / f"{key}.patch")], cwd=work, check=True, env=GIT_ENV
    )

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=work,
        capture_output=True,
        text=True,
        env={**GIT_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    assert result.returncode == 0, result.stdout


def test_the_sandbox_package_tests_pass_unpatched(tmp_path):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=SANDBOX,
        capture_output=True,
        text=True,
        env={**GIT_ENV, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    assert result.returncode == 0, result.stdout


def test_claude_code_is_built_in_and_needs_its_cli_at_startup(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", str(tmp_path))

    with pytest.raises(HarnessUnavailable, match="claude CLI"):
        resolve_harness("claude_code", PATCHES)

    claude = tmp_path / "claude"
    claude.write_text("#!/bin/sh\n")
    claude.chmod(0o755)
    assert resolve_harness("claude_code", PATCHES).__class__.__name__ == "ClaudeCodeHarness"


def test_fake_is_built_in_and_a_module_factory_is_the_extension_point(tmp_path):
    assert isinstance(resolve_harness("fake", PATCHES), FakeHarness)
    assert resolve_harness("runner.test_harness:make_custom", PATCHES).tag == "custom"


@pytest.mark.parametrize(
    "name", ["tool_loop", "nonsense", "nope.module:factory", "runner.test_harness:missing"]
)
def test_an_unusable_harness_is_named_at_startup(name):
    with pytest.raises(
        HarnessUnavailable, match=name.split(":")[0] if ":" not in name else "could not be loaded"
    ):
        resolve_harness(name, PATCHES)


class _Custom:
    tag = "custom"


def make_custom():
    return _Custom()


LARGE = {"id": "3", "title": "HOOK-102: x", "labels": ["agent:ready", "sim:large"]}


async def test_a_large_ticket_commits_half_the_patch_then_stops_at_its_whole_allowance(tmp_path):
    work = fresh_workspace(tmp_path)

    out = await FakeHarness(PATCHES).run(adapter_input(work, LARGE))

    assert out.outcome == "interrupted" and out.failure.reason == "budget"
    assert out.usage.input_tokens + out.usage.output_tokens == 1000
    changed = sh("diff", "--name-only", cwd=work).split()
    assert 0 < len(changed) < PATCHES.joinpath("HOOK-102.patch").read_text().count("diff --git")


async def test_the_next_job_on_the_branch_finishes_the_rest_of_the_patch(tmp_path):
    work = fresh_workspace(tmp_path)
    harness = FakeHarness(PATCHES)
    await harness.run(adapter_input(work, LARGE))
    sh("add", "-A", cwd=work)
    sh("commit", "-m", "wip", cwd=work)

    out = await harness.run(adapter_input(work, LARGE, branch_commits=1))

    assert out.outcome == "done"
    full = fresh_workspace(tmp_path / "full")
    sh("apply", str(PATCHES / "HOOK-102.patch"), cwd=full)
    patched = PATCHES.joinpath("HOOK-102.patch").read_text()
    for path in dict.fromkeys(re.findall(r"^diff --git a/(\S+) b/", patched, flags=re.MULTILINE)):
        assert (work / path).read_text() == (full / path).read_text()


async def test_a_large_ticket_without_a_patch_writes_a_wip_note_and_then_the_plan(tmp_path):
    work = fresh_workspace(tmp_path)
    harness = FakeHarness(PATCHES)
    ticket = {"id": "9", "title": "No key", "labels": ["sim:large"]}

    first = await harness.run(adapter_input(work, ticket))
    sh("add", "-A", cwd=work)
    sh("commit", "-m", "wip", cwd=work)
    rest = await harness.run(adapter_input(work, ticket, branch_commits=1))

    assert (first.outcome, rest.outcome) == ("interrupted", "done")
    assert (work / "agent-notes" / "9-wip.md").is_file() and (
        work / "agent-notes" / "9.md"
    ).is_file()


async def test_a_large_ticket_reworked_after_review_takes_the_rework_path(tmp_path):
    work = fresh_workspace(tmp_path)

    out = await FakeHarness(PATCHES).run(
        adapter_input(work, LARGE, branch_commits=2, feedback="more tests")
    )

    assert out.outcome == "done" and "more tests" in out.summary


@pytest.mark.parametrize(
    ("labels", "same_as_default"),
    [([], True), (["sim:large"], True), (["sim:build-new"], False)],
)
async def test_fake_reports_a_fixture_build_that_a_sim_build_label_changes(
    tmp_path, labels, same_as_default
):
    ticket = {
        "id": "12",
        "key": "#12",
        "title": "BUG-403: Login page returns 500",
        "labels": labels,
    }
    default = {"id": "12", "key": "#12", "title": "BUG-403: Login page returns 500"}

    out = await FakeHarness(PATCHES).run(adapter_input(fresh_workspace(tmp_path / "a"), ticket))
    base = await FakeHarness(PATCHES).run(adapter_input(fresh_workspace(tmp_path / "b"), default))

    assert out.workspace["layer"] == "fixture" == base.workspace["layer"]
    assert (out.workspace["commit"] == base.workspace["commit"]) is same_as_default
    assert len(out.workspace["commit"]) == 40
    assert "worker" in out.workspace["inventory"]["agents"]
