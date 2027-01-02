import asyncio
import hashlib
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import tarfile
import uuid
from pathlib import Path, PurePosixPath

import pytest

from agent_runner.harness import AdapterInput, HarnessUnavailable, Limits, Task, hc_dispatch
from agent_runner.harness.hc_dispatch import (
    HcDispatchHarness,
    SubprocessHc,
    _probe,
    _StepFailed,
    factory,
)
from targets import load as load_targets
from ticket_agent.sampler import run_id_of_folder, run_id_of_scope

TOKEN = "sk-ant-oat01-SECRET-TOKEN-VALUE"
BASE = "/home/u/.lab/worktrees"
RUN_ID = "run-HOOK-102-3f9a1c2b"
HC_LIMIT = 8 * 1024 * 1024
RESULT = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "Changed auth.py.",
    "num_turns": 4,
    "usage": {"input_tokens": 900, "output_tokens": 120},
}


def tar_of(files: dict[str, str]) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


class FakeHc:
    """Stands in for `hc`: recognises each remote step by its script and keeps the sandbox state it would hold."""

    def __init__(
        self,
        result=RESULT,
        exit_code="0",
        back: bytes | None = None,
        hang=False,
        wait_code=0,
        alive=True,
    ):
        self.calls: list[tuple[list[str], bytes | None]] = []
        self.result, self.exit_code, self.back, self.hang = result, exit_code, back, hang
        self.wait_code, self.alive = wait_code, alive
        self.events: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.project_tar: bytes | None = None
        self.sandboxes: set[str] = set()
        self.sessions: set[str] = set()
        self.fail_on: str | None = None
        self.base: str | None = None
        self.preflight_out = b""
        self.incoming = b""
        self.outgoing = b""
        self.cut_pull_short = False
        self.settings = b""
        self.build = b""

    async def exec(self, args, stdin=None):
        """Applies the limits the real `hc exec` has: 8 MiB piped in is an error, 8 MiB of output is cut silently."""
        if stdin is not None and len(stdin) > HC_LIMIT:
            self.calls.append((list(args), None))
            return 1, b'{"error":{"kind":"invalid_params","message":"at most 8 MB piped in"}}'
        code, out = await self._exec(args, stdin)
        return code, out[: HC_LIMIT + 63]

    async def _exec(self, args, stdin=None):
        self.calls.append((list(args), stdin))
        verb, script = args[0], args[-1]
        if self.fail_on and self.fail_on in script:
            return 1, b"boom"
        if verb == "run":
            self.sessions.add(args[args.index("--name") + 1])
            self.files["tok"] = self.files.get("tok", b"")  # the session reads and deletes it
            self.files.pop("tok", None)
            return 0, b""
        if verb == "wait":
            if self.hang:
                await asyncio.sleep(3600)
            return self.wait_code, b""
        if verb in ("interrupt", "kill"):
            return 0, b""
        if verb == "rm":
            self.sessions.discard(args[-1].split("/")[-1])
            return 0, b""
        if "worktree remove" in script:
            staged = re.search(r"rm -f (sfct-\S+)\.tok", script)
            if staged:
                self.sandboxes.clear()
                self.files.clear()
            return 0, b""
        if "kill -0" in script:
            if self.alive == "blip":
                return 255, b"ssh: connection reset"
            return 0, (b"alive" if self.alive else b"dead")
        if "echo $HOME" in script:
            return 0, (self.base or BASE).encode() + b"\n"
        if ".workspace-build.json" in script:
            return 0, self.build
        if hc_dispatch.WORKSPACE_SETTINGS in script:
            return 0, self.settings
        if "worktree add" in script:
            self.sandboxes.add(re.search(r"run/(\S+) ", script).group(1))
            return 0, b""
        if ".transfer-in.tgz" in script:
            if "cat >" in script:
                self.incoming = (self.incoming if "cat >>" in script else b"") + (stdin or b"")
                return 0, b""
            if "sha256sum" in script:
                return 0, hashlib.sha256(self.incoming).hexdigest().encode() + b"  -\n"
            if "tar xzf" in script:
                self.project_tar = self.incoming
                return 0, b""
        if "tar xzf" in script:
            self.project_tar = stdin
            return 0, b""
        if "tar czf" in script and ".transfer-out.tgz" in script:
            self.outgoing = self.back or tar_of({})
            digest = hashlib.sha256(self.outgoing).hexdigest()
            return 0, f"{digest}  -\n{len(self.outgoing)}\n".encode()
        if "tail -c +" in script and ".transfer-out.tgz" in script:
            start = int(re.search(r"tail -c \+(\d+)", script).group(1)) - 1
            size = int(re.search(r"head -c (\d+)", script).group(1))
            piece = self.outgoing[start : start + size]
            return 0, piece[:-1] if self.cut_pull_short and piece else piece
        if "cat >" in script:
            self.files["tok" if ".tok" in script else "prompt"] = stdin or b""
            return 0, b""
        if "tar czf" in script:
            return 0, self.back or tar_of({})
        if "stderr" in script and "tail" in script:
            return 0, b"claude: some error"
        if "/out 2>" in script:
            return 0, self.preflight_out
        if "exitcode" in script:
            if self.exit_code is None:
                return 1, b""
            return 0, self.exit_code.encode()
        if "events.jsonl" in script:
            if self.result is None:
                return 0, b""
            lines = [*self.events, self.result]
            return 0, "\n".join(json.dumps(e) for e in lines).encode()
        return 0, b""

    def argv_text(self) -> str:
        return "\n".join(" ".join(args) for args, _ in self.calls)


def harness(fake: FakeHc, template="/opt/agent-lab/workspace") -> HcDispatchHarness:
    h = HcDispatchHarness(fake, machine="lab", template=template)
    h.poll_s = 0
    return h


def session_of(calls) -> str:
    """The script the session runs: the `hc run` call wraps it in the scope launcher, which holds it as `J='...'`."""
    wrapped = next(a[-1] for a, _ in calls if a[0] == "run")
    held = re.match(r"J=(.*?); if command -v", wrapped, re.S)
    return shlex.split(held.group(1))[0]


def adapter_input(
    work: Path, timeout_s=60.0, token: str | None = TOKEN, model: str | None = "claude-sonnet-4-5"
) -> AdapterInput:
    (work / "a.txt").write_text("one")
    (work / ".git").mkdir(exist_ok=True)
    (work / ".git" / "HEAD").write_text("ref")
    return AdapterInput(
        work,
        Task({"id": "1", "key": "#1", "title": "t", "body": "b"}, "## Plan"),
        Limits(1000, timeout_s),
        "mock/fixed",
        "http://x",
        lambda p: None,
        run_token=token,
        claude_model=model,
        run_id=RUN_ID,
        job_id=f"{RUN_ID}-implement-1",
    )


async def test_token_is_staged_over_stdin_and_never_in_argv(tmp_path):
    fake = FakeHc()

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.outcome == "done"
    assert TOKEN not in fake.argv_text()
    assert any(stdin == TOKEN.encode() for _, stdin in fake.calls)
    run_args = next(a for a, _ in fake.calls if a[0] == "run")
    assert "--bg" in run_args and "claude-sonnet-4-5" in run_args[-1]
    assert TOKEN not in repr(out) and TOKEN not in out.summary + out.log_tail


async def test_cleanup_runs_on_success_failure_and_cancel(tmp_path):
    for fake in (FakeHc(), FakeHc(result=None), FakeHc(hang=True)):
        h = harness(fake)
        task = asyncio.ensure_future(h.run(adapter_input(tmp_path)))
        if fake.hang:
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        else:
            await task
        assert not fake.sandboxes and not fake.files and not fake.sessions
        assert any(a[0] == "kill" for a, _ in fake.calls)


async def test_a_staging_failure_is_a_harness_error_and_still_cleans_up(tmp_path):
    fake = FakeHc()
    fake.fail_on = "tar xzf"

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert not fake.sandboxes and not fake.sessions


async def test_changed_files_are_copied_back_to_the_workspace(tmp_path):
    fake = FakeHc(back=tar_of({"a.txt": "two", "new/b.txt": "b", ".git/HEAD": "evil"}))
    work = tmp_path / "ws"
    work.mkdir()

    await harness(fake).run(adapter_input(work))

    assert (work / "a.txt").read_text() == "two" and (work / "new/b.txt").read_text() == "b"
    assert (work / ".git/HEAD").read_text() == "ref"
    sent = tarfile.open(fileobj=io.BytesIO(fake.project_tar)).getnames()
    assert "./a.txt" in sent or "a.txt" in sent
    assert not any(".git" in n for n in sent)


async def test_a_path_escaping_the_workspace_is_not_extracted(tmp_path):
    fake = FakeHc(back=tar_of({"../escape.txt": "x"}))
    work = tmp_path / "ws"
    work.mkdir()

    out = await harness(fake).run(adapter_input(work))

    assert not (tmp_path / "escape.txt").exists()
    assert out.outcome == "failed" and out.failure.reason == "harness_error"


async def test_timeout_interrupts_the_session_and_reports_timeout(tmp_path):
    fake = FakeHc(hang=True)

    out = await harness(fake).run(adapter_input(tmp_path, timeout_s=0.2))

    assert out.outcome == "failed" and out.failure.reason == "timeout"
    assert any(a[0] == "interrupt" for a, _ in fake.calls)
    assert not fake.sandboxes and not fake.sessions


async def test_a_second_job_gets_its_own_sandbox_directory(tmp_path):
    fake = FakeHc()
    h = harness(fake)
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()

    await h.run(adapter_input(tmp_path / "a"))
    await h.run(adapter_input(tmp_path / "b"))

    names = [a[a.index("--name") + 1] for a, _ in fake.calls if a[0] == "run"]
    assert len(set(names)) == 2


async def test_usage_is_read_from_the_result_event(tmp_path):
    out = await harness(FakeHc()).run(adapter_input(tmp_path))

    assert (out.usage.input_tokens, out.usage.output_tokens) == (900, 120)
    assert out.usage.model == "claude-sonnet-4-5" and out.turns == 4
    assert out.summary == "Changed auth.py."


# The init event claude 2.1.337 printed for `-p --model haiku`, trimmed to the fields a dispatch session's has and with
# the session's own sandbox as its folder.
INIT_HAIKU = {
    "type": "system",
    "subtype": "init",
    "cwd": f"{BASE}/j0123456789ab",
    "session_id": "8c93d1a5-22d4-44e5-b50c-723ad82eba64",
    "tools": ["Read", "Glob", "Grep", "Edit", "Write"],
    "mcp_servers": [],
    "model": "claude-haiku-5-5",
    "apiKeySource": "none",
    "claude_code_version": "2.1.337",
    "output_style": "default",
}


async def test_the_usage_names_the_model_the_session_reports_not_the_alias_it_was_asked_for(
    tmp_path,
):
    """Runs recorded `haiku`, the alias, though the session ran claude-haiku-5-5, and a newer binary may map the alias
    to another model without notice."""
    fake = FakeHc()
    fake.events = [INIT_HAIKU]

    out = await harness(fake).run(adapter_input(tmp_path, model="haiku"))

    script = session_of(fake.calls)
    assert "--model haiku " in script
    assert out.usage.model == "claude-haiku-5-5"


async def test_an_error_result_or_nonzero_exit_is_a_harness_error(tmp_path):
    out = await harness(FakeHc(result={**RESULT, "is_error": True, "result": "bad"})).run(
        adapter_input(tmp_path)
    )
    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "bad" in out.failure.message

    out = await harness(FakeHc(exit_code="1")).run(adapter_input(tmp_path))
    assert out.outcome == "failed" and out.failure.reason == "harness_error"


async def test_no_run_token_fails_without_touching_hc(tmp_path):
    fake = FakeHc()

    out = await harness(fake).run(adapter_input(tmp_path, token=None))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert fake.calls == []


def test_factory_builds_a_harness_from_the_environment(monkeypatch):
    monkeypatch.setenv("SFCT_HC_MACHINE", "lab")
    monkeypatch.setenv("SFCT_HC_WORKSPACE", "/srv/workspace")

    assert isinstance(factory(), HcDispatchHarness)


@pytest.mark.parametrize("unset", ["SFCT_HC_MACHINE", "SFCT_HC_WORKSPACE"])
def test_factory_names_the_unset_setting(monkeypatch, unset):
    monkeypatch.setenv("SFCT_HC_MACHINE", "lab")
    monkeypatch.setenv("SFCT_HC_WORKSPACE", "/srv/workspace")
    monkeypatch.delenv(unset)

    with pytest.raises(HarnessUnavailable, match=f"{unset} is not set"):
        factory()


async def test_a_failing_hc_wait_check_in_does_not_fail_the_run(tmp_path):
    out = await harness(FakeHc(wait_code=1)).run(adapter_input(tmp_path))

    assert out.outcome == "done"


async def test_a_session_that_died_without_an_exit_code_fails_fast(tmp_path):
    fake = FakeHc(exit_code=None, alive=False)

    out = await asyncio.wait_for(harness(fake).run(adapter_input(tmp_path, timeout_s=600)), 5)

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert not fake.sandboxes and not fake.sessions


async def test_the_snapshot_and_worktree_add_run_under_a_flock(tmp_path):
    fake = FakeHc()

    await harness(fake).run(adapter_input(tmp_path))

    script = next(a[-1] for a, _ in fake.calls if "worktree add" in a[-1])
    assert "flock -w" in script and "9>/opt/agent-lab/workspace/.git/sfct-dispatch.lock" in script
    assert script.index("flock") < script.index("add -A") < script.index("worktree add")
    assert "commit -q -m 'dispatch snapshot' 2>/dev/null || true" not in script


async def test_cleanup_script_removes_the_staged_token_file(tmp_path):
    fake = FakeHc()

    await harness(fake).run(adapter_input(tmp_path))

    name = next(a[a.index("--name") + 1] for a, _ in fake.calls if a[0] == "run")
    script = next(a[-1] for a, _ in fake.calls if "worktree remove" in a[-1])
    assert f"rm -f {name}.tok {name}.prompt" in script


async def test_hostile_paths_are_quoted_in_every_remote_script(tmp_path):
    fake = FakeHc()
    fake.base = "/home/u v/.lab;touch pwn/worktrees"
    template = "/opt/my ws;touch pwn"

    await harness(fake, template).run(adapter_input(tmp_path))

    scripts = [a[-1] for a, _ in fake.calls if a[0] == "exec"]
    assert any("'/opt/my ws;touch pwn'" in s for s in scripts)
    assert all(
        "/home/u v/.lab;touch pwn" not in s.replace("'/home/u v/.lab;touch pwn", "")
        for s in scripts
    )


async def test_a_bad_model_name_is_a_harness_error_before_any_hc_call(tmp_path):
    for bad in ("--dangerously-skip-permissions", "a b", "x;rm -rf /", "m" * 65):
        fake = FakeHc()
        out = await harness(fake).run(adapter_input(tmp_path, model=bad))
        assert out.outcome == "failed" and out.failure.reason == "harness_error"
        assert fake.calls == []


async def test_outward_symlinks_are_not_copied_into_the_sandbox(tmp_path):
    work = tmp_path / "ws"
    work.mkdir()
    (work / "abs").symlink_to("/etc/passwd")
    (work / "up").symlink_to("../../outside")
    (work / "real.txt").write_text("x")
    (work / "rel").symlink_to("real.txt")
    fake = FakeHc()

    await harness(fake).run(adapter_input(work))

    names = tarfile.open(fileobj=io.BytesIO(fake.project_tar)).getnames()
    assert "./rel" in names and "./real.txt" in names
    assert "./abs" not in names and "./up" not in names


async def test_a_symlink_coming_back_is_skipped_and_never_written(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        link = tarfile.TarInfo("evil")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tf.addfile(link)
        data = b"ok"
        info = tarfile.TarInfo("good.txt")
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    work = tmp_path / "ws"
    work.mkdir()

    out = await harness(FakeHc(back=buf.getvalue())).run(adapter_input(work))

    assert out.outcome == "done"
    assert not (work / "evil").is_symlink() and not (work / "evil").exists()
    assert (work / "good.txt").read_text() == "ok"


async def test_a_transport_failure_in_the_liveness_probe_is_not_a_dead_session(tmp_path):
    fake = FakeHc(exit_code=None, alive="blip")

    out = await harness(fake).run(adapter_input(tmp_path, timeout_s=0.5))

    assert out.outcome == "failed" and out.failure.reason == "timeout"


def run_probe(d):
    return subprocess.run(
        ["sh", "-c", _probe(str(d))], capture_output=True, text=True
    ).stdout.strip()


def test_the_probe_reports_alive_for_a_missing_pid_file_and_dead_only_for_a_gone_process(tmp_path):
    assert run_probe(tmp_path) == "alive"
    (tmp_path / "pid").write_text(str(os.getpid()))
    assert run_probe(tmp_path) == "alive"
    done = subprocess.Popen(["true"])
    done.wait()
    (tmp_path / "pid").write_text(str(done.pid))
    assert run_probe(tmp_path) == "dead"


async def test_the_session_script_requires_the_staged_token_and_drops_other_credentials(tmp_path):
    fake = FakeHc()

    await harness(fake).run(adapter_input(tmp_path))

    script = session_of(fake.calls)
    assert '[ -s "$T" ] ||' in script and "echo 97 > exitcode; exit 97" in script
    assert script.index('[ -s "$T" ]') < script.index("CLAUDE_CODE_OAUTH_TOKEN=$(cat")
    assert script.index("unset ANTHROPIC_API_KEY ANTHROPIC_AUTH_TOKEN") < script.index("claude -p")


async def test_a_missing_staged_token_is_a_clear_harness_error(tmp_path):
    out = await harness(FakeHc(exit_code="97", result=None)).run(adapter_input(tmp_path))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "token was not staged" in out.failure.message


async def test_the_session_ignores_the_lab_users_claude_settings(tmp_path):
    fake = FakeHc()

    await harness(fake).run(adapter_input(tmp_path))

    script = session_of(fake.calls)
    for flag in (
        "--tools Read,Glob,Grep,Edit,Write",
        "--setting-sources project,local",
        "--strict-mcp-config",
        "--no-session-persistence",
    ):
        assert flag in script


async def test_cache_tokens_are_part_of_the_usage(tmp_path):
    fake = FakeHc(
        result={
            **RESULT,
            "usage": {
                **RESULT["usage"],
                "cache_read_input_tokens": 40_000,
                "cache_creation_input_tokens": 7_000,
            },
        }
    )

    out = await harness(fake).run(adapter_input(tmp_path))

    assert (out.usage.cache_read_tokens, out.usage.cache_creation_tokens) == (40_000, 7_000)


async def test_the_session_is_bounded_by_a_turn_limit_when_one_is_set(tmp_path):
    fake = FakeHc()
    inp = adapter_input(tmp_path)
    inp.limits.max_turns = 30

    await harness(fake).run(inp)

    script = session_of(fake.calls)
    assert "--max-turns 30" in script


async def test_the_session_is_bounded_by_a_lab_side_timeout(tmp_path):
    fake = FakeHc()

    await harness(fake).run(adapter_input(tmp_path, timeout_s=600))

    script = session_of(fake.calls)
    assert "timeout 590s claude -p" in script


async def test_every_instruction_points_at_the_project_directory(tmp_path):
    fake = FakeHc()

    await harness(fake).run(adapter_input(tmp_path))

    staged = next(s for a, s in fake.calls if s and b"Ticket" in s).decode()
    assert "in ./work/project" in staged and "current directory" not in staged


async def test_hc_gets_a_minimal_environment(monkeypatch):
    monkeypatch.setenv("SFCT_GIT_TOKEN", "g")
    monkeypatch.setenv("SFCT_INTEGRATION_KEY", "k")
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "t")
    seen = {}

    class Boom(Exception):
        pass

    async def fake_exec(*args, **kw):
        seen.update(kw)
        raise Boom

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec)
    try:
        await SubprocessHc._run(["ls"])
    except Boom:
        pass

    assert seen["env"]["LANG"] == "C.UTF-8" and "PATH" in seen["env"]
    assert not any(k.startswith("SFCT_") or "TOKEN" in k or "KEY" in k for k in seen["env"])


async def test_an_unpaired_machine_without_a_ssh_target_is_a_clear_error(monkeypatch, tmp_path):
    hc = SubprocessHc("lab")

    async def no_machines(args, stdin=None):
        return 0, b""

    monkeypatch.setattr(hc, "_run", no_machines)
    h = HcDispatchHarness(hc, machine="lab", template="/srv/workspace")

    out = await h.run(adapter_input(tmp_path))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "SFCT_HC_SSH_TARGET is not set" in out.failure.message


LS_PAIRED = json.dumps(
    {"machines": [{"host": "lab-host", "id": "m1", "name": "lab-host", "state": "connecting"}]}
).encode()
NAME_TAKEN = json.dumps(
    {
        "error": {
            "hint": "pick another with --name",
            "kind": "name_taken",
            "message": '"lab-host" is already a machine here',
        }
    }
).encode()


def scripted_hc(monkeypatch, ls, add_result=(0, b"")):
    hc = SubprocessHc("lab-host", ssh_target="lab@host")
    calls = []

    async def run(args, stdin=None):
        calls.append(args)
        return ls if args[:2] == ["machine", "ls"] else add_result

    monkeypatch.setattr(hc, "_run", run)
    return hc, calls


def added(calls):
    return [c for c in calls if c[:2] == ["machine", "add"]]


async def test_a_machine_listed_in_json_is_not_added_again(monkeypatch):
    hc, calls = scripted_hc(monkeypatch, (0, LS_PAIRED))

    await hc._ensure_machine()

    assert not added(calls)


async def test_an_unlisted_machine_is_added(monkeypatch):
    hc, calls = scripted_hc(monkeypatch, (0, b'{"machines":[{"name":"other"}]}'))

    await hc._ensure_machine()

    assert len(added(calls)) == 1 and added(calls)[0][-2:] == ["--name", "lab-host"]


async def test_non_json_ls_output_falls_back_to_adding(monkeypatch):
    hc, calls = scripted_hc(monkeypatch, (0, b"lab-host\n"))

    await hc._ensure_machine()

    assert len(added(calls)) == 1


async def test_json_after_extra_lines_is_still_read(monkeypatch):
    hc, calls = scripted_hc(monkeypatch, (0, b"warning\n" + LS_PAIRED + b"\n"))

    await hc._ensure_machine()

    assert not added(calls)


async def test_name_taken_on_add_counts_as_paired(monkeypatch):
    hc, calls = scripted_hc(monkeypatch, (0, b""), (1, NAME_TAKEN))

    await hc._ensure_machine()

    assert len(added(calls)) == 1 and hc._paired is True


async def test_other_add_errors_still_fail(monkeypatch):
    hc, _ = scripted_hc(monkeypatch, (0, b""), (1, b'{"error":{"kind":"ssh_failed"}}'))

    with pytest.raises(_StepFailed, match="hc machine add failed"):
        await hc._ensure_machine()


async def test_an_allow_entry_that_is_not_a_permission_rule_fails_before_the_token_is_staged(
    tmp_path,
):
    """Intent: with SFCT_HC_BASH=1 a session runs only the commands the workspace's allow list names. An entry that is
    a flag of claude's own, such as one that skips every permission check, would let any command run."""
    settings = json.loads((ROOT / "workspace-template/.claude/settings.json").read_text())
    settings["permissions"]["allow"].append("--dangerously-skip-permissions")
    fake = FakeHc()
    fake.settings = json.dumps(settings).encode()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=True)
    h.poll_s = 0

    out = await h.run(adapter_input(tmp_path))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "'--dangerously-skip-permissions', which is not a permission rule" in out.failure.message
    assert not [a for a, _ in fake.calls if a[0] == "run"]
    assert not [stdin for _, stdin in fake.calls if stdin == TOKEN.encode()]


@pytest.mark.parametrize("entry", ["Edit", "Write", "Edit(~/**)"])
async def test_a_workspace_allow_entry_for_edit_or_write_fails_before_the_token_is_staged(
    tmp_path, entry
):
    """Intent: a session's Edit and Write change files only under its sandbox's work/project. Given the workspace's
    `Write` or `Edit(~/**)` entry beside the harness's own Edit rule, a real claude 2.1.301 session wrote the lab
    user's home folder again."""
    settings = json.loads((ROOT / "workspace-template/.claude/settings.json").read_text())
    settings["permissions"]["allow"].append(entry)
    fake = FakeHc()
    fake.settings = json.dumps(settings).encode()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=True)
    h.poll_s = 0

    out = await h.run(adapter_input(tmp_path))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert (
        f"allows {entry!r}, but a dispatched session may edit files only under work/project"
        in out.failure.message
    )
    assert not [a for a, _ in fake.calls if a[0] == "run"]
    assert not [stdin for _, stdin in fake.calls if stdin == TOKEN.encode()]


async def _session_script(tmp_path, **kwargs):
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), **kwargs)
    h.poll_s = 0
    await h.run(adapter_input(tmp_path))
    return session_of(fake.calls)


def _staged_prompt(fake: FakeHc) -> str:
    return next(stdin for args, stdin in fake.calls if '.prompt"' in args[-1]).decode()


def _exported_before_claude(script: str) -> list[str]:
    """The assignments of the session script's `export` statements that run before claude starts."""
    before = script[: script.index("claude -p")]
    return [
        w
        for part in before.split("; ")
        if part.startswith("export ")
        for w in shlex.split(part)[1:]
    ]


async def test_a_bash_session_is_told_to_run_the_tests_and_its_commands_cannot_see_the_token(
    tmp_path,
):
    """Intent: a writing session on the dispatch host runs the target repo's tests, as the runner image's agent does.
    A live run on the stand-in host wrote that it could not run `python -m pytest`, because its prompt said it could
    not run commands. A command the session runs, a test the agent wrote included, must not read the run token from
    the environment of claude under /proc, which only claude's bubblewrap sandbox for each command prevents."""
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=True)
    h.poll_s = 0

    await h.run(adapter_input(tmp_path))

    script = session_of(fake.calls)
    words = shlex.split(script)
    approved = words[words.index("--allowedTools") + 1 : words.index("--disallowedTools")]
    prompt = _staged_prompt(fake)
    assert "Run the tests with `cd work/project && python -m pytest -q`" in prompt
    assert "You cannot run commands" not in prompt
    assert "Bash(python -m pytest:*)" in approved
    exported = _exported_before_claude(script)
    assert "CLAUDE_CODE_SUBPROCESS_ENV_SCRUB=1" in exported
    assert "TMPDIR=$C" in exported


def _agent_lab_verify() -> tuple[str, ...]:
    """The verify list of this repo's own target, as the engine reads it for a run on it."""
    path = Path(__file__).resolve().parents[3] / "workspaces/agent-lab/targets.yaml"
    return load_targets(path).get("agent-lab").verify


async def test_a_bash_session_is_told_the_targets_verify_commands_instead_of_the_fixed_test_line(
    tmp_path,
):
    """Intent (the dogfood pass): a session on a target whose tests are `uv run --frozen pytest` is told to run that, and
    may, not the fixed `python -m pytest -q` that fails on a repo with no pytest in its Python. Its prompt and its allow
    list both carry the target's commands, each with one `cd` into the checkout, because Claude Code refuses a command
    with two (seen in the journey's first run on the stand-in)."""
    verify = _agent_lab_verify()
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=True)
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.verify = verify

    await h.run(inp)

    script = session_of(fake.calls)
    words = shlex.split(script)
    approved = words[words.index("--allowedTools") + 1 : words.index("--disallowedTools")]
    prompt = _staged_prompt(fake)
    assert "- `cd work/project/python && uv run --frozen pytest`" in prompt
    assert "- `cd work/project/web && npm run build`" in prompt
    assert "python -m pytest" not in prompt and "You cannot run commands" not in prompt
    assert "Bash(uv run --frozen pytest:*)" in approved
    assert "Bash(uv run --frozen ruff format --check:*)" in approved
    assert "Bash(npm run build:*)" in approved
    assert "Bash(python -m pytest:*)" not in approved
    assert all(c.count("cd ") <= 1 for c in re.findall(r"^- `([^`]+)`$", prompt, re.M))


@pytest.mark.parametrize(
    "command",
    [
        "cd python && uv run --frozen pytest | tail -n 5",
        "cd python && uv run pytest > out.txt",
        "cd python",
        "uv run $(whoami)",
        "uv run pytest ; rm -rf x",
        "cd a && cd b && uv run pytest",
        "cd ../x && uv run pytest",
        "uv run ruff check && cd web && npm test",
        "cd $(whoami) && uv run pytest",
    ],
)
async def test_a_verify_command_that_cannot_be_approved_as_a_rule_fails_the_job_before_a_session_starts(
    tmp_path, command
):
    """Intent: an allow rule means what its text says. A verify command with a pipe, redirect, substitution or no command
    after its `cd` would be approved as something else than it is, so the job stops and names the command."""
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=True)
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.verify = (command,)

    out = await h.run(inp)

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert f"verify command {command!r} cannot be approved" in out.failure.message
    assert not [a for a, _ in fake.calls if a[0] == "run"]
    assert not [stdin for _, stdin in fake.calls if stdin == TOKEN.encode()]


async def test_a_session_scoped_to_a_folder_is_given_only_the_verify_commands_that_cover_it(
    tmp_path,
):
    """Intent (the dogfood plan: the target's verify commands "for its folder"): a run scoped to python, whose workspace has
    no web folder, is told about and may run the python commands and the ones from the repo root, and no web command."""
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=True)
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.workdir = "python"
    inp.verify = (*_agent_lab_verify(), "make docs")

    await h.run(inp)

    script = session_of(fake.calls)
    prompt = _staged_prompt(fake)
    assert "- `cd work/project/python && uv run --frozen pytest`" in prompt
    assert "- `cd work/project && make docs`" in prompt
    assert "npm" not in prompt and "vp install" not in prompt
    assert (
        "Bash(make docs:*)" in script
        and "Bash(uv run --frozen pytest:*)" in script
        and "Bash(npm" not in script
    )


async def test_a_session_that_cannot_run_commands_is_not_given_the_verify_commands(tmp_path):
    """Intent: a session with no Bash, as in a read-only step, is told it cannot run commands, whatever the target lists."""
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=False)
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.verify = _agent_lab_verify()

    await h.run(inp)

    assert "You cannot run commands" in _staged_prompt(fake)
    assert "uv run" not in _staged_prompt(fake)


async def test_a_bash_session_returns_its_shell_to_the_sandbox_root_after_each_command(tmp_path):
    """Intent: a session that ran the tests with the `cd work/project` its prompt names can still change the code. A
    live run on the stand-in host ran them, then had both its edits to the source refused, because the edit rule's
    `./work/project` path is read from the shell's current folder."""
    script = await _session_script(tmp_path, bash=True)

    assert "CLAUDE_BASH_MAINTAIN_PROJECT_WORKING_DIR=1" in _exported_before_claude(script)


@pytest.mark.parametrize("bash, read_only", [(False, False), (True, True)])
async def test_a_session_without_bash_is_told_it_cannot_run_commands(tmp_path, bash, read_only):
    """Intent: a session with no Bash, by default or in a read-only step, is not told to run tests it cannot run."""
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), bash=bash)
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.task.read_only = read_only

    await h.run(inp)

    script = session_of(fake.calls)
    prompt = _staged_prompt(fake)
    assert "You cannot run commands" in prompt and "Run the tests with" not in prompt
    assert "Bash" not in shlex.split(script)[shlex.split(script).index("--tools") + 1]
    assert "SUBPROCESS_ENV_SCRUB" not in script


async def test_nix_off_runs_claude_directly(tmp_path):
    script = await _session_script(tmp_path)

    assert "nix" not in script
    assert " timeout " in script and "claude -p" in script


async def test_nix_on_runs_claude_inside_the_flake_shell_when_the_workspace_has_one(tmp_path):
    script = await _session_script(tmp_path, nix=True)

    assert "if [ -f flake.nix ]" in script
    assert 'NIX="nix develop path:$PWD#worker --command"' in script
    # The timeout runs inside the shell, so it ends claude and not just the nix wrapper.
    assert "$NIX timeout " in script
    assert "nix not found" in script


async def test_nix_on_uses_the_observer_profile_for_a_read_only_step(tmp_path):
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"), nix=True)
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.task.read_only = True
    await h.run(inp)

    script = session_of(fake.calls)
    assert "#observer --command" in script and "#worker" not in script


async def test_a_read_only_step_with_an_out_folder_may_write_only_there(tmp_path):
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"))
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.task.read_only, inp.task.out_dir = True, ".factory/out"
    await h.run(inp)

    words = shlex.split(session_of(fake.calls))
    start = words.index("--allowedTools") + 1
    assert words[start : words.index("--disallowedTools")] == [
        "Read,Glob,Grep",
        "Edit(./work/project/.factory/out/**)",
    ]
    assert words[words.index("--tools") + 1] == "Read,Glob,Grep,Write"


def test_factory_turns_nix_on_only_when_asked(monkeypatch):
    monkeypatch.setenv("SFCT_HC_MACHINE", "lab")
    monkeypatch.setenv("SFCT_HC_WORKSPACE", "/srv/workspace")
    monkeypatch.delenv("SFCT_HC_NIX", raising=False)
    assert factory()._nix is False
    monkeypatch.setenv("SFCT_HC_NIX", "1")
    assert factory()._nix is True


async def test_prompt_scopes_the_session_to_the_workdir_and_names_the_context_files(tmp_path):
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template=str(tmp_path / "tpl"))
    h.poll_s = 0
    inp = adapter_input(tmp_path)
    inp.workdir = "ui/app"
    inp.context = ("AGENTS.md", "README.md")
    await h.run(inp)

    prompt = next(stdin for a, stdin in fake.calls if stdin and b"scoped to" in stdin).decode()
    assert "scoped to ./work/project/ui/app" in prompt
    assert "./work/project/AGENTS.md, ./work/project/README.md" in prompt


async def test_tool_calls_in_the_event_stream_land_in_the_trace(tmp_path):
    fake = FakeHc()
    fake.events = [
        {
            "type": "assistant",
            "message": {
                "id": "m1",
                "usage": {"input_tokens": 5, "output_tokens": 2},
                "content": [
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "Read",
                        "input": {"file_path": "a.txt"},
                    }
                ],
            },
        },
        {
            "type": "user",
            "message": {
                "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "one"}]
            },
        },
    ]
    entries = []
    inp = adapter_input(tmp_path)
    inp.trace = lambda e: entries.append(e) or len(entries)

    out = await harness(fake).run(inp)

    assert out.outcome == "done"
    assert [(e.kind, e.tool) for e in entries] == [("tool_call", "Read"), ("tool_result", "Read")]
    assert entries[1].ref == 1 and entries[1].ok is True
    assert "stream-json" in fake.argv_text()


async def test_the_reasoning_effort_is_passed_to_claude_and_recorded_in_the_usage(tmp_path):
    fake = FakeHc()
    inp = adapter_input(tmp_path)
    inp.claude_effort = "high"

    out = await harness(fake).run(inp)

    script = session_of(fake.calls)
    assert "--effort high" in script
    assert out.usage.effort == "high"


async def test_no_effort_flag_is_sent_when_none_is_chosen(tmp_path):
    fake = FakeHc()

    out = await harness(fake).run(adapter_input(tmp_path))

    script = session_of(fake.calls)
    assert "--effort" not in script
    assert out.usage.effort == ""


async def test_an_unknown_effort_is_refused_before_anything_runs(tmp_path):
    fake = FakeHc()
    inp = adapter_input(tmp_path)
    inp.claude_effort = "ultra"

    out = await harness(fake).run(inp)

    assert out.outcome == "failed" and fake.calls == []


async def test_the_lab_side_timeout_exit_is_reported_as_a_timeout(tmp_path):
    out = await harness(FakeHc(exit_code="124")).run(adapter_input(tmp_path, timeout_s=30))

    assert out.outcome == "failed" and out.failure.reason == "timeout"
    assert "did not finish within 30s" in out.failure.message


async def test_a_failing_machine_ls_is_not_reported_as_an_unpaired_machine(monkeypatch, tmp_path):
    hc = SubprocessHc("lab")

    async def ls_fails(args, stdin=None):
        return 255, b"ssh: connect to host timed out"

    monkeypatch.setattr(hc, "_run", ls_fails)
    out = await HcDispatchHarness(hc, machine="lab", template="/srv/workspace").run(
        adapter_input(tmp_path)
    )

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "hc machine ls failed (status 255)" in out.failure.message
    assert "timed out" in out.failure.message and "not paired" not in out.failure.message


def preflight_input(work: Path) -> AdapterInput:
    inp = adapter_input(work, token=None)
    inp.task.preflight = True
    return inp


async def test_preflight_runs_the_workspace_script_with_no_token_or_claude(tmp_path):
    fake = FakeHc(exit_code="0")
    fake.preflight_out = b"PASS  git is available\nPREFLIGHT OK\n"
    out = await harness(fake).run(preflight_input(tmp_path))
    assert out.outcome == "done" and "PREFLIGHT OK" in out.summary
    run = next(a for a, _ in fake.calls if a[0] == "run")
    assert "bash .claude/preflight.sh worker" in run[-1] and "claude -p" not in run[-1]
    assert fake.project_tar is None and "tok" not in fake.files and "prompt" not in fake.files


async def test_a_failed_preflight_check_reports_only_the_failing_lines(tmp_path):
    fake = FakeHc(exit_code="1")
    fake.preflight_out = (
        b"PASS  git is available\nFAIL  git identity not set\nPREFLIGHT FAILED (1 failed)\n"
    )
    out = await harness(fake).run(preflight_input(tmp_path))
    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "FAIL  git identity not set" in out.failure.message
    assert "git is available" not in out.failure.message


async def test_a_preflight_script_fault_is_not_reported_as_a_failed_check(tmp_path):
    fake = FakeHc(exit_code="2")
    fake.preflight_out = b"unknown profile"
    out = await harness(fake).run(preflight_input(tmp_path))
    assert out.outcome == "failed" and "status 2" in out.failure.message


async def test_preflight_cleans_up_its_sandbox(tmp_path):
    fake = FakeHc(exit_code="0")
    await harness(fake).run(preflight_input(tmp_path))
    assert fake.sandboxes == set() or any("worktree remove" in " ".join(a) for a, _ in fake.calls)


def test_the_preflight_exports_the_workspace_settings_env(tmp_path):
    import subprocess

    from agent_runner.harness.hc_dispatch import SETTINGS_ENV

    (tmp_path / ".claude").mkdir()
    (tmp_path / ".claude" / "settings.json").write_text(
        '{"env": {"KUBECONFIG": "/x y/k", "BAD-NAME": "1", "GIT_CONFIG_GLOBAL": "/g"}}'
    )
    run = subprocess.run(
        ["sh", "-c", SETTINGS_ENV + 'echo "[$KUBECONFIG][$GIT_CONFIG_GLOBAL]"'],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert run.stdout.strip() == "[/x y/k][/g]"


def test_the_preflight_env_export_is_harmless_without_settings(tmp_path):
    import subprocess

    from agent_runner.harness.hc_dispatch import SETTINGS_ENV

    run = subprocess.run(
        ["sh", "-c", SETTINGS_ENV + "echo ok"], cwd=tmp_path, capture_output=True, text=True
    )
    assert run.stdout.strip() == "ok" and run.returncode == 0


LAB_HOME = "/home/lab"


class LabHost(FakeHc):
    """Runs the sandbox root step, the staging steps and the session script in a real shell whose HOME is the lab
    user's, with a runtime folder of its own. The session's `claude` is a stand-in that keeps the arguments it got."""

    def __init__(self, root: Path) -> None:
        super().__init__()
        self.runtime = root / "run" / "user" / "1000"
        self.runtime.mkdir(parents=True, mode=0o700)
        self.session_dir = root / "session"
        self.session_dir.mkdir()
        self.temp = root / "tmp"
        self.temp.mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        for name, body in (
            ("claude", "printf '%s\\0' \"$@\" > argv"),
            ("timeout", 'shift; exec "$@"'),
        ):
            (self.bin / name).write_text(f"#!/bin/sh\n{body}\n")
            (self.bin / name).chmod(0o755)
        self.staged: list[Path] = []
        self.claude_args: list[str] = []

    def _shell(self, script: str, stdin: bytes | None = None, cwd: Path | None = None) -> bytes:
        env = {
            "HOME": LAB_HOME,
            "PATH": f"{self.bin}:{os.environ['PATH']}",
            "XDG_RUNTIME_DIR": str(self.runtime),
            "TMPDIR": str(self.temp),
        }
        run = subprocess.run(
            ["sh", "-c", script], input=stdin, env=env, cwd=cwd, capture_output=True, check=True
        )
        return run.stdout

    async def _exec(self, args, stdin=None):
        script = args[-1]
        if args[0] == "exec" and ("echo $HOME" in script or 'cat > "$XDG_RUNTIME_DIR/' in script):
            self.calls.append((list(args), stdin))
            return 0, self._shell(script, stdin)
        if args[0] == "run":
            self.calls.append((list(args), stdin))
            self.staged = sorted(self.runtime.iterdir())
            self._shell(script, cwd=self.session_dir)
            self.claude_args = (self.session_dir / "argv").read_text().split("\0")[:-1]
            return 0, b""
        return await super()._exec(args, stdin)


async def sandbox_and_denied_reads(tmp_path, host: LabHost | None = None) -> tuple[str, list[str]]:
    """The folder the session starts in and the Read rules `claude` gets once the session's shell has expanded them."""
    host = host or LabHost(tmp_path / "lab")
    work = tmp_path / "work"
    work.mkdir()
    await harness(host).run(adapter_input(work))
    run_args = next(a for a, _ in host.calls if a[0] == "run")
    rules = host.claude_args[host.claude_args.index("--disallowedTools") + 1].split(",")
    return run_args[run_args.index("--cwd") + 1], rules


def refuses(rule: str, path: str) -> bool:
    """Whether a Read rule refuses `path`, by the gitignore rules Claude Code documents: `//` starts an absolute path,
    `~/` the home folder, `**` crosses folders, `*` and `?` stay within one folder, and a rule matching a folder refuses
    everything under it. claude 2.1.301 also refuses the folder `dir` itself for a `dir/**` rule."""
    pattern = re.fullmatch(r"Read\((.+)\)", rule).group(1)
    if pattern.startswith("//"):
        pattern = pattern[1:]
    elif pattern.startswith("~/"):
        pattern = LAB_HOME + pattern[1:]
    else:
        raise AssertionError(
            f"{rule} is relative, so what it refuses depends on the session's folder"
        )
    parts = re.split(r"(\*\*|\*|\?)", pattern)
    wild = {"**": ".*", "*": "[^/]*", "?": "[^/]"}
    regex = re.compile("".join(wild.get(p, re.escape(p)) for p in parts))
    target = PurePosixPath(path)
    return any(regex.fullmatch(str(p)) for p in (target, *target.parents)) or (
        pattern.endswith("/**") and path == pattern.removesuffix("/**")
    )


async def test_a_session_may_read_its_own_sandbox(tmp_path):
    # A real claude session was refused every read of its sandbox, which is under the lab user's home, while the
    # rules held Read(~/**).
    sandbox, rules = await sandbox_and_denied_reads(tmp_path)

    assert sandbox.startswith(f"{LAB_HOME}/.lab/worktrees/{RUN_ID}/implement-1-")
    for path in (
        sandbox,
        f"{sandbox}/work/project",
        f"{sandbox}/work/project/README.md",
        f"{sandbox}/work/project/src/acme/webhooks.py",
    ):
        assert [r for r in rules if refuses(r, path)] == [], path


async def test_a_session_may_not_read_proc_or_the_lab_users_credential_stores(tmp_path):
    _, rules = await sandbox_and_denied_reads(tmp_path)

    for path in (
        "/proc/self/environ",
        "/proc/1/environ",
        f"{LAB_HOME}/.ssh/id_ed25519",
        f"{LAB_HOME}/.gnupg/private-keys-v1.d/k.key",
        f"{LAB_HOME}/.claude/.credentials.json",
        f"{LAB_HOME}/.claude.json",
        f"{LAB_HOME}/.config/gh/hosts.yml",
        f"{LAB_HOME}/.local/share/keyrings/login.keyring",
        f"{LAB_HOME}/.netrc",
        f"{LAB_HOME}/.git-credentials",
        f"{LAB_HOME}/.aws/credentials",
        f"{LAB_HOME}/.azure/accessTokens.json",
        f"{LAB_HOME}/.kube/config",
        f"{LAB_HOME}/.docker/config.json",
        f"{LAB_HOME}/.npmrc",
        f"{LAB_HOME}/.pypirc",
        f"{LAB_HOME}/.bash_history",
    ):
        assert any(refuses(r, path) for r in rules), path


async def test_a_session_may_not_read_the_tokens_and_prompts_staged_for_any_job(tmp_path):
    # Every job's token and prompt wait in the lab user's runtime folder until that job's session starts, so a session
    # running beside another job could read that job's token there.
    host = LabHost(tmp_path / "lab")
    _, rules = await sandbox_and_denied_reads(tmp_path, host)

    assert [p.suffix for p in host.staged] == [".prompt", ".tok"]
    for path in (*host.staged, host.runtime / "j0123456789ab.tok", host.runtime):
        assert any(refuses(r, str(path)) for r in rules), path


def approves_edit(rule: str, path: str, cwd: str) -> bool:
    """Whether an --allowedTools rule approves an Edit or Write of `path`, by the rules Claude Code documents: a bare
    Edit or Write approves every path, a path starting `./` is taken from the session's folder, `//` from the root and
    `~/` from the home folder, `**` crosses folders, and a rule matching a folder covers everything under it. claude
    2.1.301 applies an Edit rule to Write too. A Write rule with a path is read the same way, which approves at least
    as much as claude 2.1.301 does."""
    name, _, spec = rule.partition("(")
    if name not in ("Edit", "Write"):
        return False
    if not spec:
        return True
    pattern = spec.removesuffix(")")
    if pattern.startswith("//"):
        pattern = pattern[1:]
    elif pattern.startswith("~/"):
        pattern = LAB_HOME + pattern[1:]
    elif pattern.startswith("./"):
        pattern = cwd + pattern[1:]
    else:
        raise AssertionError(f"{rule} is not a path form this check reads")
    parts = re.split(r"(\*\*|\*|\?)", pattern)
    wild = {"**": ".*", "*": "[^/]*", "?": "[^/]"}
    regex = re.compile("".join(wild.get(p, re.escape(p)) for p in parts))
    target = PurePosixPath(path)
    return any(regex.fullmatch(str(p)) for p in (target, *target.parents))


@pytest.mark.parametrize("bash", [False, True])
async def test_a_session_may_edit_and_write_only_under_its_work_project(tmp_path, bash):
    """Intent: a session's Edit and Write change files only under its sandbox's work/project, the folder copied back
    over the job workspace. Approved a bare Edit,Write, a real claude 2.1.301 session wrote the lab user's home folder,
    another run's sandbox, the template workspace, the sandbox's own AGENTS.md and /tmp."""
    host = LabHost(tmp_path / "lab")
    host.settings = (ROOT / "workspace-template/.claude/settings.json").read_bytes()
    work = tmp_path / "work"
    work.mkdir()
    h = HcDispatchHarness(host, machine="lab", template="/opt/agent-lab/workspace", bash=bash)
    h.poll_s = 0

    out = await h.run(adapter_input(work))

    assert out.outcome == "done"
    run_args = next(a for a, _ in host.calls if a[0] == "run")
    sandbox = run_args[run_args.index("--cwd") + 1]
    args = host.claude_args
    # claude splits each --allowedTools word at the commas outside a rule's brackets.
    rules = [
        rule
        for word in args[args.index("--allowedTools") + 1 : args.index("--disallowedTools")]
        for rule in re.findall(r"[^,(]+(?:\([^)]*\))?", word)
    ]
    for path in (
        f"{sandbox}/work/project/README.md",
        f"{sandbox}/work/project/docs/guides/new-guide.md",
        f"{sandbox}/work/project/.github/workflows/ci.yml",
    ):
        assert any(approves_edit(r, path, sandbox) for r in rules), path
    for path in (
        f"{LAB_HOME}/outside-sandbox.txt",
        f"{LAB_HOME}/.profile",
        f"{LAB_HOME}/.lab/worktrees/j0123456789ab/work/project/README.md",
        "/opt/agent-lab/workspace/CLAUDE.md",
        f"{sandbox}/AGENTS.md",
        f"{sandbox}/.claude/settings.local.json",
        f"{sandbox}/work/escape.md",
        f"{sandbox}/work/project-evil/x.md",
        "/tmp/planted.txt",
    ):
        assert [r for r in rules if approves_edit(r, path, sandbox)] == [], path


async def test_a_session_may_not_read_its_own_or_another_runs_claude_code_state(tmp_path):
    """Intent: moving Claude Code's state from ~/.claude into the sandbox keeps it as unreadable to the session as it
    was there, for its own session and for a run beside it."""
    host = LabHost(tmp_path / "lab")
    sandbox, rules = await sandbox_and_denied_reads(tmp_path, host)
    beside = f"{LAB_HOME}/.lab/worktrees/run-8-89abcdef/plan-1-0123"

    for path in (
        f"{sandbox}/.claude-session/config/.claude.json",
        f"{sandbox}/.claude-session/config/backups/.claude.json.backup.1798648377533",
        f"{beside}/.claude-session/config/policy-limits.json",
        f"{host.temp}/sfct-89abcdef-plan-1-0123/claude-1000",
    ):
        assert any(refuses(r, path) for r in rules), path


def test_bash_is_off_unless_the_operator_opts_in(monkeypatch):
    from agent_runner.harness import hc_dispatch

    monkeypatch.setenv("SFCT_HC_MACHINE", "lab")
    monkeypatch.setenv("SFCT_HC_WORKSPACE", "/srv/workspace")
    monkeypatch.delenv("SFCT_HC_BASH", raising=False)
    assert hc_dispatch.factory()._bash is False

    monkeypatch.setenv("SFCT_HC_BASH", "1")
    assert hc_dispatch.factory()._bash is True


async def test_copying_the_workspace_is_not_held_to_the_short_step_limit(tmp_path, monkeypatch):
    class SlowCopy(FakeHc):
        async def exec(self, args, stdin=None):
            if "tar xzf" in args[-1] or "tar czf" in args[-1]:
                await asyncio.sleep(0.2)
            return await super().exec(args, stdin)

    monkeypatch.setattr("agent_runner.harness.hc_dispatch.STEP_TIMEOUT_S", 0.05)

    out = await harness(SlowCopy()).run(adapter_input(tmp_path))

    assert out.outcome == "done"


async def test_a_slow_step_that_is_not_a_copy_still_hits_the_short_limit(tmp_path, monkeypatch):
    class SlowRead(FakeHc):
        async def exec(self, args, stdin=None):
            if "cat " in args[-1] and "exitcode" in args[-1]:
                await asyncio.sleep(0.2)
            return await super().exec(args, stdin)

    monkeypatch.setattr("agent_runner.harness.hc_dispatch.STEP_TIMEOUT_S", 0.05)

    out = await harness(SlowRead()).run(adapter_input(tmp_path))

    assert out.outcome == "failed"


@pytest.mark.asyncio
async def test_a_workspace_over_the_hc_stdin_limit_is_copied_in_pieces(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    inp = adapter_input(work)
    (work / "big.bin").write_bytes(os.urandom(20 * 1024 * 1024))
    fake = FakeHc()
    out = await harness(fake).run(inp)
    assert out.outcome == "done", out.failure
    assert len(fake.project_tar) > HC_LIMIT
    sent = [len(stdin) for _, stdin in fake.calls if stdin]
    assert max(sent) <= 4 * 1024 * 1024
    with tarfile.open(fileobj=io.BytesIO(fake.project_tar)) as tf:
        assert "./big.bin" in tf.getnames()


@pytest.mark.asyncio
async def test_a_workspace_over_the_hc_output_limit_comes_back_whole(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    big = os.urandom(20 * 1024 * 1024)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo("big.bin")
        info.size = len(big)
        tf.addfile(info, io.BytesIO(big))
    out = await harness(FakeHc(back=buf.getvalue())).run(adapter_input(work))
    assert out.outcome == "done", out.failure
    assert (work / "big.bin").read_bytes() == big


@pytest.mark.asyncio
async def test_a_copy_back_cut_short_fails_loudly_and_changes_nothing(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    fake = FakeHc(back=tar_of({"a.txt": "two"}))
    fake.cut_pull_short = True
    out = await harness(fake).run(adapter_input(work))
    assert out.outcome == "failed"
    assert "cut short or changed in transit" in out.failure.message
    assert (work / "a.txt").read_text() == "one"


@pytest.mark.asyncio
async def test_a_host_copy_that_does_not_match_is_refused(tmp_path):
    class Corrupting(FakeHc):
        async def _exec(self, args, stdin=None):
            if stdin and ".transfer-in.tgz" in args[-1]:
                stdin = stdin[:-1]
            return await super()._exec(args, stdin)

    work = tmp_path / "w"
    work.mkdir()
    out = await harness(Corrupting()).run(adapter_input(work))
    assert out.outcome == "failed"
    assert "does not match what was sent" in out.failure.message


@pytest.mark.asyncio
async def test_the_bulk_steps_raise_hcs_own_exec_timeout(tmp_path):
    work = tmp_path / "w"
    work.mkdir()
    fake = FakeHc()
    await harness(fake).run(adapter_input(work))
    copy_calls = [a for a, _ in fake.calls if any(".transfer-" in x for x in a[-1:])]
    assert copy_calls
    for args in copy_calls:
        assert "--timeout" in args
        assert 60 < int(args[args.index("--timeout") + 1]) <= 600


@pytest.mark.parametrize("test_command", ["python -m pytest -q", None])
def test_the_implement_prompt_asks_for_planned_test_changes_and_bans_only_hiding_failures(
    tmp_path, test_command
):
    # N8T-14: "Do not change the tests" after the plan made a session skip the tests the plan named.
    from agent_runner.harness.claude_code import build_prompt

    inp = adapter_input(tmp_path)
    inp.task.plan_md = (
        "1. Fix driver.go\n2. Update TestMainDriver_GetTLSConfig in ftpserver_test.go"
    )
    prompt = build_prompt(inp, test_command=test_command)

    assert "Make every test change the approved plan or the ticket asks for" in prompt
    assert "never weaken or delete a test only to hide a failure" in prompt
    assert "Do not change the tests" not in prompt
    assert "do not change the tests" not in prompt
    assert prompt.index("Approved plan:") < prompt.index("Make every test change")


ROOT = Path(__file__).resolve().parents[3]
needs_build_tools = pytest.mark.skipif(
    not (shutil.which("flock") and shutil.which("jq")),
    reason="the run start build needs util-linux flock and jq, as the dispatch host has",
)


def host_env(tmp_path: Path) -> dict[str, str]:
    """What a script on the dispatch host runs with: no git config of the person running the tests."""
    (tmp_path / "runtime").mkdir(exist_ok=True)
    return {
        "PATH": os.environ["PATH"],
        "HOME": str(tmp_path),
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_NOSYSTEM": "1",
        "XDG_RUNTIME_DIR": str(tmp_path / "runtime"),
    }


def git_on_host(env: dict[str, str], *args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        env=env,
        check=check,
        capture_output=True,
        text=True,
    ).stdout.strip()


@pytest.fixture
def checkout(tmp_path) -> Path:
    """The factory checkout on the dispatch host, as provisioning leaves it: this repo's template, layers and build
    script at one commit."""
    src = tmp_path / "factory"
    for part in ("workspace-template", "workspaces"):
        shutil.copytree(ROOT / part, src / part, symlinks=True)
    (src / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts" / "build-workspace.sh", src / "scripts")
    env = host_env(tmp_path)
    git_on_host(env, "-C", str(src), "init", "-q")
    git_on_host(env, "-C", str(src), "add", "-A")
    git_on_host(env, "-C", str(src), "commit", "-q", "-m", "provisioned")
    return src


class DispatchHostHc(FakeHc):
    """FakeHc, except that the sandbox, allow list and cleanup scripts run in sh on this machine, so the build, the
    lock, the worktree and the settings file are the build script's, flock's and git's own. `cut` keeps, for each
    sandbox as it was cut, the commit named by the newest build in its history and its AGENTS.md."""

    def __init__(self, tmp_path: Path):
        super().__init__()
        self.base = str(tmp_path / "host" / "worktrees")
        self.env = host_env(tmp_path)
        self.cut: list[tuple[str, str]] = []

    async def _exec(self, args, stdin=None):
        script = args[-1]
        if args[0] == "exec" and hc_dispatch.WORKSPACE_SETTINGS in script:
            self.calls.append((list(args), stdin))
            proc = await asyncio.to_thread(
                subprocess.run, ["sh", "-c", script], capture_output=True, env=self.env
            )
            return proc.returncode, proc.stdout + proc.stderr
        if args[0] == "exec" and ("worktree add" in script or "worktree remove" in script):
            proc = await asyncio.to_thread(
                subprocess.run, ["sh", "-c", script], capture_output=True, env=self.env
            )
            if proc.returncode:
                self.calls.append((list(args), stdin))
                return proc.returncode, proc.stdout + proc.stderr
            if "worktree add" in script:
                sandbox = Path(re.search(r"run/\S+ (\S+)", script).group(1))
                # A sandbox with no build in its history records an empty commit, for the test to report.
                build = git_on_host(
                    self.env,
                    *("-C", str(sandbox), "log", "-1", "--format=%s", "--grep=^build: "),
                    check=False,
                )
                self.cut.append((build.rsplit(" ", 1)[-1], (sandbox / "AGENTS.md").read_text()))
        return await super()._exec(args, stdin)


def building_harness(
    host: DispatchHostHc, workspace: Path, checkout: Path, layer="agent-lab"
) -> HcDispatchHarness:
    h = HcDispatchHarness(
        host, machine="lab", template=str(workspace), source=str(checkout), layer=layer
    )
    h.poll_s = 0
    return h


def job_of(tmp_path: Path, run_id: str) -> AdapterInput:
    work = tmp_path / "jobs" / uuid.uuid4().hex
    work.mkdir(parents=True)
    inp = adapter_input(work)
    inp.run_id = run_id
    inp.job_id = f"{run_id}-implement-1"
    return inp


@needs_build_tools
async def test_a_runs_first_job_builds_the_workspace_and_cuts_its_sandbox_from_the_build(
    tmp_path, checkout, monkeypatch
):
    """Intent: each run start builds the dispatch host's workspace from the factory checkout with its layer, and the
    job's sandbox is cut from that build."""
    host = DispatchHostHc(tmp_path)
    workspace = tmp_path / "host" / "workspace"
    monkeypatch.setattr(hc_dispatch, "SubprocessHc", lambda *args: host)
    monkeypatch.setenv("SFCT_HC_MACHINE", "lab")
    monkeypatch.setenv("SFCT_HC_WORKSPACE", str(workspace))
    monkeypatch.setenv("SFCT_HC_WORKSPACE_SOURCE", str(checkout))
    monkeypatch.setenv("SFCT_HC_WORKSPACE_LAYER", "agent-lab")
    h = factory()
    h.poll_s = 0

    out = await h.run(job_of(tmp_path, "run-7-0123abcd"))

    assert out.outcome == "done"
    c1 = git_on_host(host.env, "-C", str(checkout), "rev-parse", "HEAD")
    [(built_from, agents)] = host.cut
    assert built_from == c1[:12]
    layer_addition = (checkout / "workspaces/agent-lab/AGENTS.append.md").read_text()
    assert agents.endswith(layer_addition)
    subjects = git_on_host(host.env, "-C", str(workspace), "log", "--format=%s").splitlines()
    assert f"build: workspace-template and agent-lab layer at {c1[:12]}" in subjects
    assert not any(Path(host.base).iterdir())


@needs_build_tools
async def test_a_bash_session_pre_approves_exactly_the_built_workspaces_allow_list(
    tmp_path, checkout
):
    """Intent: with SFCT_HC_BASH=1 a session runs exactly the commands the workspace's .claude/settings.json allow list
    names, and the pytest the prompt tells it to run, and every other command is refused. claude 2.1.301 ignores that
    list in a sandbox nobody has trusted, so the harness must pass it, and acceptEdits approved touch, mkdir, cp, mv
    and rm with no entry for them."""
    host = DispatchHostHc(tmp_path)
    h = HcDispatchHarness(
        host,
        machine="lab",
        template=str(tmp_path / "host" / "workspace"),
        bash=True,
        source=str(checkout),
        layer="agent-lab",
    )
    h.poll_s = 0

    out = await h.run(job_of(tmp_path, "run-9-bash"))

    assert out.outcome == "done"
    words = shlex.split(session_of(host.calls))
    start = words.index("--allowedTools") + 1
    approved = words[start : words.index("--disallowedTools")]
    named = {
        *json.loads((checkout / "workspace-template/.claude/settings.json").read_text())[
            "permissions"
        ]["allow"],
        *json.loads((checkout / "workspaces/agent-lab/settings.add.json").read_text())[
            "permissions"
        ]["allow"],
    }
    pytest_rules = ["Bash(python -m pytest:*)", "Bash(python3 -m pytest:*)", "Bash(pytest:*)"]
    assert approved[:2] == ["Read,Glob,Grep", hc_dispatch.EDIT_RULE]
    assert sorted(approved[2:]) == sorted([*pytest_rules, *named])
    assert words[words.index("--tools") + 1] == "Read,Glob,Grep,Edit,Write,Bash"
    assert words[words.index("--permission-mode") + 1] == "dontAsk"


@needs_build_tools
async def test_a_runs_later_jobs_keep_the_build_it_started_with(tmp_path, checkout):
    """Intent: a build at another run's start never changes a run between its steps."""
    host = DispatchHostHc(tmp_path)
    h = building_harness(host, tmp_path / "host" / "workspace", checkout)
    c1 = git_on_host(host.env, "-C", str(checkout), "rev-parse", "HEAD")

    await h.run(job_of(tmp_path, "run-1-aaaaaaaa"))
    with (checkout / "workspace-template/AGENTS.md").open("a") as f:
        f.write("\n- A rule merged while run 1 waits at its plan gate.\n")
    git_on_host(host.env, "-C", str(checkout), "commit", "-q", "-am", "newer")
    c2 = git_on_host(host.env, "-C", str(checkout), "rev-parse", "HEAD")
    await h.run(job_of(tmp_path, "run-2-bbbbbbbb"))
    await h.run(job_of(tmp_path, "run-1-aaaaaaaa"))
    await h.run(job_of(tmp_path, "run-2-bbbbbbbb"))

    assert [built_from for built_from, _ in host.cut] == [c1[:12], c2[:12], c1[:12], c2[:12]]
    assert ["merged while run 1 waits" in agents for _, agents in host.cut] == [
        False,
        True,
        False,
        True,
    ]


@needs_build_tools
async def test_a_failed_build_fails_the_job_before_any_sandbox_or_session(tmp_path, checkout):
    host = DispatchHostHc(tmp_path)
    workspace = tmp_path / "host" / "workspace"
    h = building_harness(host, workspace, checkout, layer="no-such-layer")

    out = await h.run(job_of(tmp_path, "run-3-cccccccc"))

    assert out.outcome == "failed" and out.failure.reason == "harness_error"
    assert "has no workspaces/no-such-layer/" in out.failure.message
    assert host.cut == [] and not any(args[0] == "run" for args, _ in host.calls)
    assert not (workspace / ".git" / "sfct-runs" / "run-3-cccccccc").exists()


@needs_build_tools
async def test_no_other_job_gets_the_lock_between_a_runs_build_and_its_sandbox(tmp_path, checkout):
    """Intent: the run start build holds the dispatch lock together with the snapshot and the worktree add, so another
    job's commit cannot land between this run's build and the commit its sandbox is cut from."""
    host = DispatchHostHc(tmp_path)
    workspace = tmp_path / "host" / "workspace"
    workspace.mkdir(parents=True)
    git_on_host(host.env, "-C", str(workspace), "init", "-q")
    built, fired = tmp_path / "built", tmp_path / "fired"
    os.mkfifo(built)
    # The build's own commit signals the other job, which then waits for the lock while the build still holds it.
    hook = workspace / ".git" / "hooks" / "post-commit"
    hook.write_text(
        "#!/bin/sh\n"
        'case "$(git log -1 --format=%s)" in build:*) '
        f"[ -e {fired} ] || {{ : > {fired}; echo built > {built}; }};; esac\n"
    )
    hook.chmod(0o755)

    def other_job() -> None:
        built.read_text()
        subprocess.run(
            ["flock", "-w", "30", str(workspace / ".git" / "sfct-dispatch.lock")]
            + [
                "git",
                "-C",
                str(workspace),
                "-c",
                "user.name=o",
                "-c",
                "user.email=o@example.invalid",
            ]
            + ["commit", "-q", "--allow-empty", "-m", "another job"],
            env=host.env,
            check=True,
        )

    other = asyncio.ensure_future(asyncio.to_thread(other_job))
    try:
        out = await building_harness(host, workspace, checkout).run(
            job_of(tmp_path, "run-4-dddddddd")
        )
    finally:
        # A build that never committed leaves the other job waiting on the pipe, which would hang the test run.
        signalled = fired.exists()
        if not signalled:
            built.write_text("unblock")
        await other

    assert out.outcome == "done" and signalled
    pinned = (workspace / ".git" / "sfct-runs" / "run-4-dddddddd").read_text().strip()
    assert git_on_host(host.env, "-C", str(workspace), "log", "-1", "--format=%s") == "another job"
    assert git_on_host(host.env, "-C", str(workspace), "rev-parse", "HEAD~1") == pinned


@pytest.mark.parametrize("run_id", ["", "../../hooks/pre-commit", ".", "..", "run 1;touch pwn"])
async def test_a_run_id_that_cannot_name_a_pin_file_fails_before_any_hc_call(tmp_path, run_id):
    """A run id names the run's pin file in the workspace's git folder, so one that is empty or could leave that
    folder or the shell word is refused before anything reaches the dispatch host."""
    fake = FakeHc()
    h = HcDispatchHarness(fake, machine="lab", template="/srv/workspace", source="/srv/factory")
    inp = adapter_input(tmp_path)
    inp.run_id = run_id

    out = await h.run(inp)

    assert out.outcome == "failed" and "valid run id" in out.failure.message
    assert fake.calls == []


needs_session_tools = pytest.mark.skipif(
    not (shutil.which("flock") and shutil.which("timeout")),
    reason="the sandbox and session scripts need util-linux flock and coreutils timeout, as a dispatch host has",
)


class ShellHost:
    """Stands in for `hc` by running every script it is given in sh on this machine, with the lab user's home, temp
    and runtime folders under the test's folder and `claude` being the stand-in dispatch host's fake, which leaves its
    state where claude 2.1.301 does unless the session points it elsewhere. `hc run --bg` returns once the session
    has ended."""

    def __init__(self, tmp_path: Path):
        self.home, self.temp, bin_dir = tmp_path / "home", tmp_path / "tmp", tmp_path / "bin"
        for folder in (self.home, self.temp, bin_dir):
            folder.mkdir()
        (bin_dir / "claude").symlink_to(ROOT / "python" / "dispatch_host" / "fake-claude")
        self.env = host_env(tmp_path) | {
            "HOME": str(self.home),
            "TMPDIR": str(self.temp),
            "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        }

    async def exec(self, args, stdin=None):
        if args[0] in ("wait", "kill", "rm", "interrupt"):
            return 0, b""
        proc = await asyncio.to_thread(
            subprocess.run,
            ["sh", "-c", args[-1]],
            input=stdin or b"",
            capture_output=True,
            env=self.env,
            cwd=args[args.index("--cwd") + 1] if args[0] == "run" else None,
        )
        return proc.returncode, proc.stdout if proc.returncode == 0 else proc.stdout + proc.stderr


@needs_session_tools
async def test_a_session_leaves_no_claude_code_state_in_the_lab_users_home_or_temp_folder(tmp_path):
    """Intent: after a dispatched run the lab user's home holds nothing Claude Code wrote for the session. A real
    claude session left ~/.claude.json, ~/.claude and /tmp/claude-<uid> on the dispatch host after every run."""
    host = ShellHost(tmp_path)
    workspace = host.home / "workspace"
    workspace.mkdir()
    (workspace / "AGENTS.md").write_text("# The lab workspace\n")
    for step in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "workspace"]):
        git_on_host(host.env, "-C", str(workspace), *step)
    h = HcDispatchHarness(host, machine="lab", template=str(workspace))
    h.poll_s = 0
    job = tmp_path / "job"
    job.mkdir()

    out = await h.run(adapter_input(job))

    assert out.outcome == "done", out.failure
    assert "Changed by the stand-in claude" in (job / "README.md").read_text()
    left = sorted(
        str(p.relative_to(host.home))
        for p in host.home.rglob("*")
        if not p.is_relative_to(workspace)
    )
    assert left == [".lab", ".lab/worktrees"]
    assert list(host.temp.iterdir()) == []


BUILD = {
    "layer": "agent-lab",
    "commit": "55146f5aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "inventory": {"agents": ["worker"], "guard_patterns": 12},
}


async def test_the_job_reports_the_workspace_build_its_sandbox_holds(tmp_path):
    fake = FakeHc(result=RESULT)
    fake.build = json.dumps(BUILD).encode()

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.outcome == "done"
    assert out.workspace == BUILD
    assert f"{BASE}/" in next(a[-1] for a, _ in fake.calls if ".workspace-build.json" in a[-1])


async def test_a_failed_job_still_reports_the_build_it_ran_in(tmp_path):
    fake = FakeHc(result=RESULT, exit_code="1")
    fake.build = json.dumps(BUILD).encode()

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.outcome == "failed"
    assert out.workspace == BUILD


@pytest.mark.parametrize(
    "content",
    [b"", b"not json", b"[1]", b'{"layer":"agent-lab"}', b'{"commit":"abc"}'],
    ids=["no file", "not json", "not an object", "no commit", "no layer"],
)
async def test_a_copy_with_no_usable_build_file_has_no_workspace(tmp_path, content):
    fake = FakeHc(result=RESULT)
    fake.build = content

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.outcome == "done"
    assert out.workspace is None


async def test_the_dispatched_result_lines_permission_denials_reach_the_adapter_output(tmp_path):
    """Issue #225: the dispatch harness reads the same result line, so its allow-list refusals are counted too."""
    fake = FakeHc()
    denial = {"tool_name": "Bash", "tool_use_id": "t1", "tool_input": {"command": "npm install"}}
    fake.result = {**fake.result, "permission_denials": [denial]}

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.permission_denials == [denial]


@pytest.mark.asyncio
async def test_the_copy_back_leaves_out_what_a_verify_command_builds(tmp_path):
    """Dogfood run 282 failed at the mirror on python/.venv/lib64, the symlink `uv run` makes in the session's workspace."""
    work = tmp_path / "w"
    work.mkdir()
    fake = FakeHc(back=tar_of({"a.txt": "two"}))
    out = await harness(fake).run(adapter_input(work))
    assert out.outcome == "done", out.failure
    pack = next(a[-1] for a, _ in fake.calls if "tar czf" in a[-1] and ".transfer-out.tgz" in a[-1])

    src = tmp_path / "host"
    (src / "python" / ".venv" / "lib").mkdir(parents=True)
    (src / "python" / ".venv" / "lib64").symlink_to("lib")
    (src / "python" / ".venv" / "lib" / "x.py").write_text("x")
    (src / "web" / "node_modules" / "p").mkdir(parents=True)
    (src / "web" / "node_modules" / "p" / "i.js").write_text("i")
    (src / "python" / "pkg" / "__pycache__").mkdir(parents=True)
    (src / "python" / "pkg" / "__pycache__" / "m.pyc").write_text("c")
    (src / "python" / "pkg" / "m.py").write_text("m")
    (src / "README.md").write_text("r")
    script = pack.replace(re.search(r"cd (\S+) &&", pack).group(1), str(src), 1)
    archive = re.search(r"tar czf (\S+)", script).group(1)
    script = script.replace(archive, str(tmp_path / "out.tgz"))
    subprocess.run(["sh", "-c", script], check=True, capture_output=True)
    with tarfile.open(tmp_path / "out.tgz") as tf:
        names = sorted(m.name for m in tf.getmembers() if not m.isdir())
    assert names == ["./README.md", "./python/pkg/m.py"]


def cut_names(calls) -> tuple[str, str, str]:
    """The scope unit, the worktree folder and the branch the sandbox-cutting script of a run made."""
    wrapped = next(a[-1] for a, _ in calls if a[0] == "run")
    session = re.search(r"--unit=(\S+) ", wrapped).group(1)
    cut = next(a[-1] for a, _ in calls if "worktree add" in a[-1])
    branch, folder = re.search(r"worktree add -q -b run/(\S+) (\S+)", cut).groups()
    return session, folder, branch


async def test_every_name_of_a_job_parses_back_to_its_run_and_two_attempts_differ(tmp_path):
    """Intent: issue #191, the sampler finds a run by its scope name and worktree folder, so the names built here
    must be ones `run_id_of_scope` and `run_id_of_folder` read back to the run id."""
    seen = []
    for attempt in ("a", "b"):
        fake = FakeHc()
        h = harness(fake)
        (tmp_path / attempt).mkdir()
        inp = adapter_input(tmp_path / attempt)
        inp.run_id, inp.job_id = "run-HOOK-102-3f9a1c2b", "run-HOOK-102-3f9a1c2b-implement-2"
        await h.run(inp)
        seen.append(cut_names(fake.calls))

    for session, folder, branch in seen:
        suffix = session.rsplit("-", 1)[1]
        assert re.fullmatch(r"[0-9a-f]{4}", suffix)
        assert session == f"sfct-run-HOOK-102-3f9a1c2b-implement-2-{suffix}"
        assert run_id_of_scope(f"{session}.scope") == "run-HOOK-102-3f9a1c2b"
        assert folder == f"{BASE}/run-HOOK-102-3f9a1c2b/implement-2-{suffix}"
        assert run_id_of_folder(folder, BASE) == "run-HOOK-102-3f9a1c2b"
        assert branch == f"run-HOOK-102-3f9a1c2b-implement-2-{suffix}"
    assert len({names[0] for names in seen}) == 2
    assert len({names[1] for names in seen}) == 2
    assert len({names[2] for names in seen}) == 2


@pytest.mark.parametrize(
    "step", ["preflight", "plan", "implement", "investigate", "shape", "baseline"]
)
async def test_the_hc_session_name_fits_the_32_characters_hc_allows_and_names_its_run(
    tmp_path, step
):
    """Intent: issue #191. `hc run --name` refuses over 32 characters (seen on the stand-in host: `bad name`), and the
    full `sfct-<job_id>-<attempt>` is longer, so the session carries the run id's hex suffix."""
    fake = FakeHc()
    inp = adapter_input(tmp_path)
    inp.run_id, inp.job_id = "run-HOOK-102-3f9a1c2b", f"run-HOOK-102-3f9a1c2b-{step}-12"

    await harness(fake).run(inp)

    session = next(a[a.index("--name") + 1] for a, _ in fake.calls if a[0] == "run")
    assert len(session) <= 32
    assert re.fullmatch(rf"sfct-3f9a1c2b-{step[:9]}[a-z_]*-12-[0-9a-f]{{4}}", session)


async def test_a_job_that_is_not_of_its_run_is_refused_before_any_hc_call(tmp_path):
    """Intent: issue #191, a job id that does not start with the run id would put a sandbox under the wrong run."""
    fake = FakeHc()
    inp = adapter_input(tmp_path)
    inp.job_id = "run-other-00000000-implement-1"

    out = await harness(fake).run(inp)

    assert out.outcome == "failed" and not fake.calls


@needs_build_tools
async def test_cleanup_of_one_job_leaves_a_sibling_job_of_the_same_run(tmp_path, checkout):
    """Intent: issue #191, clean-up removes only the job's own folder and branch, and the run's folder once it is
    empty. A folder another job of the run holds, a parallel or a lost one, must survive."""
    host = DispatchHostHc(tmp_path)
    workspace = tmp_path / "host" / "workspace"
    h = building_harness(host, workspace, checkout)
    run_id = "run-7-0123abcd"
    sibling = Path(host.base) / run_id / "implement-2-beef"
    (sibling / "work").mkdir(parents=True)
    (sibling / "work" / "edit.txt").write_text("the sibling job's edit")

    out = await h.run(job_of(tmp_path, run_id))

    assert out.outcome == "done"
    assert (sibling / "work" / "edit.txt").read_text() == "the sibling job's edit"
    assert sorted(p.name for p in (Path(host.base) / run_id).iterdir()) == ["implement-2-beef"]
    assert git_on_host(host.env, "-C", str(workspace), "branch", "--list", "run/*") == ""

    shutil.rmtree(sibling)
    await h.run(job_of(tmp_path, run_id))

    assert not (Path(host.base) / run_id).exists()


def scope_host(tmp_path: Path, systemd_run: str | None, systemctl: str | None = "exit 0") -> dict:
    """A PATH holding only stand-ins for the user service manager's two commands, with sh and the basics from this machine."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for name, body in (("systemd-run", systemd_run), ("systemctl", systemctl)):
        if body is not None:
            (bin_dir / name).write_text(f"#!/bin/sh\n{body}\n")
            (bin_dir / name).chmod(0o755)
    return {"PATH": f"{bin_dir}:/usr/bin:/bin"}


def launch(
    tmp_path: Path, env: dict, unit="sfct-run-7-0123abcd-plan-1-beef"
) -> subprocess.CompletedProcess:
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    inner = "echo $$ > pid; echo ran > ran"
    return subprocess.run(
        ["sh", "-c", hc_dispatch._in_scope(unit, inner)], cwd=sandbox, env=env, capture_output=True
    )


# Stand-in for `systemd-run --user --scope`: records the unit and execs the command, as the real one does in the same process.
RUN_SCOPE = (
    'for a in "$@"; do case "$a" in --unit=*) echo "${a#--unit=}" > ../unit;; esac; done; '
    'while [ "$1" != sh ]; do shift; done; exec "$@"'
)


def test_a_session_on_a_host_with_a_user_service_manager_runs_in_the_job_scope(tmp_path):
    """Intent: issue #191, one transient scope sfct-<job_id>-<attempt>.scope per job where a user service manager exists."""
    launch(tmp_path, scope_host(tmp_path, RUN_SCOPE))

    assert (tmp_path / "unit").read_text().strip() == "sfct-run-7-0123abcd-plan-1-beef"
    assert (tmp_path / "sandbox" / "ran").exists()
    assert (tmp_path / "sandbox" / "pid").read_text().strip().isdigit()


def test_a_host_without_a_user_service_manager_runs_the_session_in_its_own_shell(tmp_path):
    """Intent: issue #191, where no scope can be made the session starts as its own process-group leader."""
    done = launch(tmp_path, scope_host(tmp_path, RUN_SCOPE, systemctl="exit 1"))

    assert done.returncode == 0 and not (tmp_path / "unit").exists()
    assert (tmp_path / "sandbox" / "ran").exists()


def test_a_scope_systemd_refuses_leaves_a_pid_and_its_message_for_the_harness_to_read(tmp_path):
    """Intent: a launcher that fails must not look like a live session. `_probe` reads a missing pid file as alive and
    would hold the job for its whole timeout, so the pid is written before the launcher and its stderr is kept."""
    launch(tmp_path, scope_host(tmp_path, 'echo "Failed to start transient scope" >&2; exit 1'))
    sandbox = tmp_path / "sandbox"

    assert not (sandbox / "ran").exists()
    assert (sandbox / "pid").read_text().strip().isdigit()
    assert "Failed to start transient scope" in (sandbox / "stderr").read_text()
    probe = subprocess.run(["sh", "-c", _probe(str(sandbox))], capture_output=True, text=True)
    assert probe.stdout.strip() == "dead"


needs_user_service_manager = pytest.mark.skipif(
    subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True).returncode != 0
    if shutil.which("systemctl") and shutil.which("systemd-run")
    else True,
    reason="no user service manager on this machine",
)


@needs_user_service_manager
def test_the_scope_is_a_real_transient_scope_the_sampler_reads_back_to_its_run(tmp_path):
    """Intent: issue #191, with a real user service manager the session's processes sit in the cgroup
    sfct-<job_id>-<attempt>.scope, the name the sampler's `read_scopes` finds, and the pid file is the session's own."""
    sandbox = tmp_path / "sandbox"
    sandbox.mkdir()
    # A run id of its own, so two suites starting together on one computer never ask systemd for the same unit.
    run_id = f"run-7-{uuid.uuid4().hex[:8]}"
    unit = f"sfct-{run_id}-plan-1-beef"
    inner = "echo $$ > pid; cat /proc/self/cgroup > cgroup"

    done = subprocess.run(
        ["sh", "-c", hc_dispatch._in_scope(unit, inner)], cwd=sandbox, capture_output=True
    )

    assert done.returncode == 0, done.stderr
    assert (sandbox / "cgroup").read_text().strip().endswith(f"/{unit}.scope")
    assert run_id_of_scope(f"{unit}.scope") == run_id
    assert (sandbox / "pid").read_text().strip().isdigit()


async def test_a_preflight_that_dies_names_the_error_the_launcher_left(tmp_path):
    """Intent: a scope systemd refuses fails a run's first hc job, the preflight, and the launcher's message in the
    sandbox's stderr file must reach the run page as the session path's does."""
    fake = FakeHc(exit_code=None, alive=False)
    h = harness(fake)

    out = await h.run(preflight_input(tmp_path))

    assert out.outcome == "failed"
    assert out.failure.message == "the preflight ended without a result: claude: some error"


async def test_claudes_temp_folder_is_short_enough_for_its_bridge_sockets(tmp_path):
    """Intent: issue #191 nested each sandbox one folder deeper, and claude's Bash sandbox then failed to start ("Failed
    to create bridge sockets") in the --bash-sandbox journey, because a unix socket path is cut at 107 bytes. On main
    its temp folder path held 70 bytes with `/claude-<uid>`; it must not be longer than that for the longest names."""
    fake = FakeHc()
    inp = adapter_input(tmp_path)
    inp.run_id, inp.job_id = "run-bash-sandbox-3f9a1c2b", "run-bash-sandbox-3f9a1c2b-investigate-12"

    await harness(fake).run(inp)

    script = session_of(fake.calls)
    assert 'TB="${TMPDIR:-/tmp}"' in script
    folder = re.search(r'C="\$TB/(\S+?)"', script).group(1)
    assert len(f"/tmp/{folder}/claude-1000") <= 70


async def test_a_session_refuses_a_temp_folder_someone_made_first(tmp_path, monkeypatch):
    """Intent: the session's temp folder is in a folder other local users can write to, with its name in `ps`. A
    folder already there was not made by this session, so the session must end instead of using it."""
    attempt = uuid.UUID(int=0xBEEF << 112)
    monkeypatch.setattr(hc_dispatch.uuid, "uuid4", lambda: attempt)
    host = LabHost(tmp_path / "lab")
    planted = host.temp / f"sfct-3f9a1c2b-implement-1-{attempt.hex[:4]}"
    planted.mkdir()
    inp = adapter_input(tmp_path)
    inp.run_id, inp.job_id = "run-7-3f9a1c2b", "run-7-3f9a1c2b-implement-1"

    with pytest.raises(
        subprocess.CalledProcessError
    ) as ended:  # the session shell exits 1 before claude starts
        await harness(host).run(inp)

    assert ended.value.returncode == 1
    assert (host.session_dir / "exitcode").read_text().strip() == "1"
    assert b"could not be created" in ended.value.stderr
    assert not (host.session_dir / "argv").exists()
