import asyncio
import io
import json
import re
import tarfile
from pathlib import Path

from agent_runner.harness import AdapterInput, Limits, Task
from agent_runner.harness.hc_dispatch import HcDispatchHarness, factory

TOKEN = "sk-ant-oat01-SECRET-TOKEN-VALUE"
BASE = "/home/u/.lab/worktrees"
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

    def __init__(self, result=RESULT, exit_code="0", back: bytes | None = None, hang=False):
        self.calls: list[tuple[list[str], bytes | None]] = []
        self.result, self.exit_code, self.back, self.hang = result, exit_code, back, hang
        self.files: dict[str, bytes] = {}
        self.project_tar: bytes | None = None
        self.sandboxes: set[str] = set()
        self.sessions: set[str] = set()
        self.fail_on: str | None = None

    async def exec(self, args, stdin=None):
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
            return 0, b""
        if verb in ("interrupt", "kill"):
            return 0, b""
        if verb == "rm":
            self.sessions.discard(args[-1].split("/")[-1])
            return 0, b""
        if "worktree remove" in script:
            self.sandboxes.clear()
            self.files.clear()
            return 0, b""
        if "echo $HOME" in script:
            return 0, BASE.rsplit("/", 1)[0].encode() + b"/worktrees\n"
        if "worktree add" in script:
            self.sandboxes.add(re.search(r"run/(j[0-9a-f]+)", script).group(1))
            return 0, b""
        if "tar xzf" in script:
            self.project_tar = stdin
            return 0, b""
        if "cat >" in script:
            self.files["tok" if ".tok" in script else "prompt"] = stdin or b""
            return 0, b""
        if "tar czf" in script:
            return 0, self.back or tar_of({})
        if "stderr" in script and "tail" in script:
            return 0, b"claude: some error"
        if "exitcode" in script:
            return 0, self.exit_code.encode()
        if "result.json" in script:
            return 0, json.dumps(self.result).encode() if self.result is not None else b""
        return 0, b""

    def argv_text(self) -> str:
        return "\n".join(" ".join(args) for args, _ in self.calls)


def harness(fake: FakeHc) -> HcDispatchHarness:
    h = HcDispatchHarness(fake, machine="lab", template="/opt/agent-lab/workspace")
    h.poll_s = 0
    return h


def adapter_input(work: Path, timeout_s=60.0, token: str | None = TOKEN) -> AdapterInput:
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
        claude_model="claude-sonnet-4-5",
    )


async def test_token_is_staged_over_stdin_and_never_in_argv(tmp_path):
    fake = FakeHc()

    out = await harness(fake).run(adapter_input(tmp_path))

    assert out.outcome == "done"
    assert TOKEN not in fake.argv_text()
    assert any(stdin == TOKEN.encode() for _, stdin in fake.calls)
    run_args = next(a for a, _ in fake.calls if a[0] == "run")
    assert "--bg" in run_args and "claude-sonnet-4-5" in run_args[-1]
    assert "--allowedTools Read,Glob,Grep,Edit,Write" in run_args[-1]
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


async def test_usage_is_read_from_the_result_json(tmp_path):
    out = await harness(FakeHc()).run(adapter_input(tmp_path))

    assert (out.usage.input_tokens, out.usage.output_tokens) == (900, 120)
    assert out.usage.model == "claude-sonnet-4-5" and out.turns == 4
    assert out.summary == "Changed auth.py."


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
    monkeypatch.setenv("AIATM_HC_MACHINE", "ozzy2")

    assert isinstance(factory(), HcDispatchHarness)
