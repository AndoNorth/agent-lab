import asyncio
import json
import os
import signal
import sys
import textwrap
from pathlib import Path

import pytest

from agent_runner.env import harness_env
from agent_runner.harness import AdapterInput, Limits, Task
from agent_runner.harness.claude_code import ALLOWED_TOOLS, ClaudeCodeHarness, build_prompt
from agent_runner.trace import TraceSink
from providers.model import resolve_model

FAKE_CLAUDE = textwrap.dedent(
    """\
    #!{python}
    import json, os, pathlib, sys
    here = pathlib.Path(__file__).parent
    (here / "record.json").write_text(json.dumps({{"argv": sys.argv[1:], "env": dict(os.environ), "cwd": os.getcwd(), "stdin": sys.stdin.read()}}))
    for line in (here / "scenario.jsonl").read_text().splitlines():
        if line == "SLEEP":
            import subprocess, time
            child = subprocess.Popen(["sleep", "300"])
            (here / "child.pid").write_text(str(child.pid))
            time.sleep(300)
        else:
            print(line, flush=True)
    sys.exit(int((here / "exit").read_text()) if (here / "exit").exists() else 0)
    """
)


def event(**kw) -> str:
    return json.dumps(kw)


ASSISTANT = lambda msg_id, *blocks, tokens=(10, 5): event(
    type="assistant",
    message={
        "id": msg_id,
        "role": "assistant",
        "content": list(blocks),
        "usage": {"input_tokens": tokens[0], "output_tokens": tokens[1]},
    },
)
USER = lambda *blocks: event(type="user", message={"role": "user", "content": list(blocks)})
RESULT = lambda **kw: event(
    **{
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "result": "Changed webhooks.py.",
        "num_turns": 3,
        "total_cost_usd": 0.05,
        "usage": {"input_tokens": 900, "output_tokens": 120},
        **kw,
    }
)

HAPPY = [
    ASSISTANT(
        "m1",
        {"type": "thinking", "thinking": "hmm"},
        {
            "type": "tool_use",
            "id": "t1",
            "name": "Read",
            "input": {"file_path": "src/acme/webhooks.py"},
        },
    ),
    USER({"type": "tool_result", "tool_use_id": "t1", "content": "1\tcode\n2\tmore"}),
    ASSISTANT(
        "m2",
        {
            "type": "tool_use",
            "id": "t2",
            "name": "Edit",
            "input": {"file_path": "src/acme/webhooks.py", "old_string": "a", "new_string": "b"},
        },
    ),
    USER(
        {
            "type": "tool_result",
            "tool_use_id": "t2",
            "content": [{"type": "text", "text": "File edited"}],
        }
    ),
    ASSISTANT(
        "m3",
        {
            "type": "tool_use",
            "id": "t3",
            "name": "Bash",
            "input": {"command": "python -m pytest -q"},
        },
    ),
    USER({"type": "tool_result", "tool_use_id": "t3", "content": "1 failed", "is_error": True}),
    ASSISTANT("m4", {"type": "text", "text": "All done.\nSecond line."}),
    RESULT(),
]


def install(tmp_path: Path, scenario: list[str], exit_code: int | None = None) -> str:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    claude = bin_dir / "claude"
    claude.write_text(FAKE_CLAUDE.format(python=sys.executable))
    claude.chmod(0o755)
    (bin_dir / "scenario.jsonl").write_text("\n".join(scenario) + "\n")
    if exit_code is not None:
        (bin_dir / "exit").write_text(str(exit_code))
    return str(claude)


def make_input(
    tmp_path: Path, model="ollama/gemma4:latest", environ=None, **task
) -> tuple[AdapterInput, TraceSink, list[dict]]:
    workspace = tmp_path / "ws"
    workspace.mkdir(exist_ok=True)
    sink = TraceSink()
    progress: list[dict] = []
    ticket = {
        "id": "2",
        "key": "#2",
        "title": "Sign payloads",
        "body": "Add a header.",
        "acceptance_criteria": ["Header is hex"],
    }
    inp = AdapterInput(
        workspace,
        Task(ticket, "## Plan\n1. Sign", **task),
        Limits(10_000, 60),
        model,
        "http://ollama:11434",
        progress.append,
        env=harness_env(
            resolve_model(model, {"SFCT_OLLAMA_HOST": "http://ollama:11434"}),
            workspace,
            environ or {"PATH": os.environ["PATH"]},
        ),
        trace=sink,
    )
    return inp, sink, progress


async def test_a_run_maps_the_event_stream_onto_the_neutral_trace_and_the_adapter_output(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, HAPPY))
    inp, sink, progress = make_input(tmp_path)

    out = await harness.run(inp)

    assert out.outcome == "done" and out.summary == "Changed webhooks.py." and out.turns == 3
    assert (
        out.usage.input_tokens,
        out.usage.output_tokens,
        out.usage.requests,
        out.usage.model,
    ) == (900, 120, 4, "ollama/gemma4:latest")
    assert out.cost_usd is None  # Claude Code prices an unknown local model at a made-up rate
    rows = [(e.seq, e.kind, e.tool, e.category, e.summary, e.ok, e.ref) for e in sink.entries]
    assert rows == [
        (1, "tool_call", "Read", "read", "Read src/acme/webhooks.py", None, None),
        (2, "tool_result", "Read", "read", "1 code", True, 1),
        (3, "tool_call", "Edit", "edit", "Edit src/acme/webhooks.py", None, None),
        (4, "tool_result", "Edit", "edit", "File edited", True, 3),
        (5, "tool_call", "Bash", "bash", "Bash: python -m pytest -q", None, None),
        (6, "tool_result", "Bash", "bash", "1 failed", False, 5),
        (7, "text", None, None, "All done.", None, None),
    ]
    assert sink.entries[0].args == {"file_path": "src/acme/webhooks.py"}
    assert sink.entries[3].result == "File edited" and sink.tool_calls == 3
    assert progress[-1] == {"turns": 4, "tokens_so_far": 60, "last_tool": None}


async def test_the_command_is_headless_denies_by_default_and_names_the_bare_model(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))
    inp, _, _ = make_input(tmp_path)

    await harness.run(inp)

    record = json.loads((tmp_path / "bin" / "record.json").read_text())
    argv = record["argv"]
    assert argv[0] == "-p" and argv[argv.index("--model") + 1] == "gemma4:latest"
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert (
        argv[argv.index("--allowedTools") + 1] == ALLOWED_TOOLS
        and "Bash(python -m pytest:*)" in ALLOWED_TOOLS
    )
    assert "Bash(git" not in ALLOWED_TOOLS and "--effort" not in argv
    assert {"--disable-slash-commands", "--no-session-persistence", "--verbose"} <= set(argv)
    assert argv[argv.index("--output-format") + 1] == "stream-json"
    assert record["cwd"] == str(tmp_path / "ws")


async def test_a_read_only_session_with_an_out_folder_may_write_only_there(tmp_path):
    """Shape and investigate sessions write their artifacts as files, the design's piece 2."""
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))
    inp, _, _ = make_input(tmp_path)
    inp.task.read_only, inp.task.out_dir = True, ".factory/out"

    await harness.run(inp)

    argv = json.loads((tmp_path / "bin" / "record.json").read_text())["argv"]
    assert argv[argv.index("--tools") + 1] == "Read,Glob,Grep,Write"
    assert argv[argv.index("--allowedTools") + 1] == "Read,Glob,Grep,Edit(./.factory/out/**)"


async def test_the_prompt_goes_through_stdin_and_carries_the_ticket_plan_and_feedback(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))
    inp, _, _ = make_input(tmp_path, feedback="missing tests", branch_commits=1)

    await harness.run(inp)

    prompt = json.loads((tmp_path / "bin" / "record.json").read_text())["stdin"]
    assert prompt == build_prompt(inp)
    for text in (
        "#2: Sign payloads",
        "Add a header.",
        "- Header is hex",
        "## Plan\n1. Sign",
        "missing tests",
        "1 commit(s) of earlier work",
    ):
        assert text in prompt


async def test_the_process_gets_the_runner_made_environment_and_a_placeholder_key(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))
    inp, _, _ = make_input(
        tmp_path,
        environ={
            "PATH": os.environ["PATH"],
            "SFCT_GIT_TOKEN": "ghp_x",
            "ANTHROPIC_API_KEY": "sk-ant-api03-real",
        },
    )

    await harness.run(inp)

    env = json.loads((tmp_path / "bin" / "record.json").read_text())["env"]
    assert (
        env["ANTHROPIC_BASE_URL"] == "http://ollama:11434"
        and env["ANTHROPIC_API_KEY"] == "placeholder"
    )
    assert {
        env["ANTHROPIC_MODEL"],
        env["ANTHROPIC_DEFAULT_HAIKU_MODEL"],
        env["ANTHROPIC_DEFAULT_OPUS_MODEL"],
    } == {"gemma4:latest"}
    # Its config and caches live beside the workspace, so none of it can end up in the published branch.
    assert env["HOME"] == str(tmp_path / "harness-home") and env["CLAUDE_CONFIG_DIR"].startswith(
        str(tmp_path / "harness-home")
    )
    assert (tmp_path / "harness-home").is_dir() and not (tmp_path / "ws" / ".claude").exists()
    assert (
        "SFCT_GIT_TOKEN" not in env
        and "sk-ant-api03-real" not in json.dumps(env)
        and "CLAUDE_CODE_OAUTH_TOKEN" not in env
    )


async def test_the_haiku_switch_is_env_only_a_low_effort_cost_and_the_key_in_the_harness_env(
    tmp_path,
):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))
    inp, _, _ = make_input(
        tmp_path,
        model="anthropic/claude-haiku-5-5",
        environ={"PATH": os.environ["PATH"], "ANTHROPIC_API_KEY": "sk-ant-api03-spendcapped"},
    )

    out = await harness.run(inp)

    record = json.loads((tmp_path / "bin" / "record.json").read_text())
    argv = record["argv"]
    assert (
        argv[argv.index("--model") + 1] == "claude-haiku-5-5"
        and argv[argv.index("--effort") + 1] == "low"
    )
    assert record["env"]["ANTHROPIC_API_KEY"] == "sk-ant-api03-spendcapped"
    assert record["env"]["ANTHROPIC_BASE_URL"] == "https://api.anthropic.com"
    assert out.cost_usd == 0.05 and out.usage.model == "anthropic/claude-haiku-5-5"


async def test_an_error_result_is_a_harness_error_with_the_usage_it_reported(tmp_path):
    scenario = [
        ASSISTANT("m1", {"type": "text", "text": "x"}),
        RESULT(
            is_error=True, subtype="error_during_execution", result="API Error: 402 out of budget"
        ),
    ]
    harness = ClaudeCodeHarness(install(tmp_path, scenario, exit_code=1))
    inp, _, _ = make_input(tmp_path)

    out = await harness.run(inp)

    assert (
        out.outcome == "failed"
        and out.failure.reason == "harness_error"
        and "402 out of budget" in out.failure.message
    )
    assert out.usage.input_tokens == 900


async def test_no_result_event_is_a_harness_error_that_quotes_stderr_or_the_exit_code(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, ["not json at all"], exit_code=3))
    inp, _, _ = make_input(tmp_path)

    out = await harness.run(inp)

    assert (
        out.outcome == "failed"
        and out.failure.reason == "harness_error"
        and "status 3" in out.failure.message
    )


async def test_a_missing_binary_is_reported_and_not_raised(tmp_path):
    harness = ClaudeCodeHarness(sys.executable)
    harness._binary = str(tmp_path / "gone")
    inp, _, _ = make_input(tmp_path)

    out = await harness.run(inp)

    assert out.outcome == "failed" and "could not start" in out.failure.message


async def test_a_cancel_kills_the_whole_process_group_including_a_child_the_agent_started(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, ["SLEEP"]))
    inp, _, _ = make_input(tmp_path)
    task = asyncio.create_task(harness.run(inp))
    pid_file = tmp_path / "bin" / "child.pid"
    for _ in range(200):
        if pid_file.exists() and pid_file.read_text():
            break
        await asyncio.sleep(0.05)
    child = int(pid_file.read_text())

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    for _ in range(100):
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        await asyncio.sleep(0.05)
    else:
        os.kill(child, signal.SIGKILL)
        raise AssertionError("the child the agent started survived the cancel")


async def test_a_refused_signal_is_logged_and_never_waited_on_forever(monkeypatch, caplog):
    from agent_runner.harness import claude_code

    proc = await asyncio.create_subprocess_exec("sleep", "30", start_new_session=True)
    monkeypatch.setattr(
        os, "killpg", lambda pid, sig: (_ for _ in ()).throw(PermissionError("not permitted"))
    )
    try:
        await asyncio.wait_for(claude_code._kill_group(proc), 5)
    finally:
        monkeypatch.undo()
        proc.kill()
        await proc.wait()

    assert "CAP_KILL" in caplog.text


def gateway_input(tmp_path: Path, model="anthropic/claude-haiku-5-5") -> AdapterInput:
    inp, _, _ = make_input(tmp_path, model=model)
    workspace = inp.workspace
    env = harness_env(
        resolve_model(model, {}),
        workspace,
        {"PATH": os.environ["PATH"], "ANTHROPIC_API_KEY": "sk-ant-api03-real"},
        inference_url="http://inference-gateway:8400/",
        run_id="run-2-aaaaaaaa",
        job_id="run-2-aaaaaaaa-implement-1",
    )
    return AdapterInput(
        workspace,
        inp.task,
        inp.limits,
        model,
        env["ANTHROPIC_BASE_URL"],
        lambda p: None,
        env=env,
        trace=TraceSink(),
        via_gateway=True,
    )


def test_through_the_gateway_the_harness_gets_a_run_path_a_job_header_and_only_the_placeholder_key():
    env = harness_env(
        resolve_model("anthropic/claude-haiku-5-5", {}),
        Path("/jobs/j/workspace"),
        {"PATH": "/bin", "ANTHROPIC_API_KEY": "sk-ant-api03-real"},
        inference_url="http://inference-gateway:8400/",
        run_id="run-2-aaaaaaaa",
        job_id="run-2-aaaaaaaa-implement-1",
    )

    assert env["ANTHROPIC_BASE_URL"] == "http://inference-gateway:8400/run/run-2-aaaaaaaa"
    assert env["ANTHROPIC_CUSTOM_HEADERS"] == "X-Job-Id: run-2-aaaaaaaa-implement-1"
    assert env["ANTHROPIC_API_KEY"] == "placeholder"


async def test_through_the_gateway_the_whole_provider_model_string_is_sent_so_the_gateway_can_route(
    tmp_path,
):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))

    await harness.run(gateway_input(tmp_path, "ollama/gemma4:latest"))

    record = json.loads((tmp_path / "bin" / "record.json").read_text())
    assert record["argv"][record["argv"].index("--model") + 1] == "ollama/gemma4:latest"
    assert record["env"]["ANTHROPIC_MODEL"] == "ollama/gemma4:latest"
    assert record["env"]["ANTHROPIC_BASE_URL"] == "http://inference-gateway:8400/run/run-2-aaaaaaaa"


@pytest.mark.parametrize(
    ("sentinel", "reason"),
    [
        ("[gateway:budget]", "budget"),
        ("[gateway:no_allowance]", "budget"),
        ("[gateway:rate_limit]", "rate_limit"),
    ],
)
async def test_a_gateway_refusal_ends_the_job_interrupted_not_failed(tmp_path, sentinel, reason):
    scenario = [
        ASSISTANT("m1", {"type": "text", "text": "working"}),
        RESULT(
            is_error=True,
            subtype="error_during_execution",
            result=f"API Error: 402 stop here. {sentinel}",
        ),
    ]
    harness = ClaudeCodeHarness(install(tmp_path, scenario, exit_code=1))

    out = await harness.run(gateway_input(tmp_path))

    assert out.outcome == "interrupted" and out.failure.reason == reason
    assert out.usage.input_tokens == 900


async def test_a_stalled_upstream_the_gateway_cut_is_a_failure_with_a_plain_message(tmp_path):
    scenario = [RESULT(is_error=True, result="API Error: 402 cut. [gateway:upstream_timeout]")]
    harness = ClaudeCodeHarness(install(tmp_path, scenario, exit_code=1))

    out = await harness.run(gateway_input(tmp_path))

    assert (
        out.outcome == "failed"
        and out.failure.reason == "harness_error"
        and "stopped answering" in out.failure.message
    )


def test_answers_render_from_the_stored_question_and_answer_shape():
    from agent_runner.harness.claude_code import build_prompt

    task = Task({"id": "1", "key": "#1", "title": "t", "body": "b"}, "## Plan")
    task.answers = [{"question": "Which hash?", "answer": "sha256"}, {"answer": "only this"}]
    inp = AdapterInput(Path("."), task, Limits(1, 1), "m", "http://x", lambda p: None)

    prompt = build_prompt(inp)

    assert "- Which hash?: sha256" in prompt and "- only this" in prompt and "None" not in prompt


GUARD_BLOCK = (
    "Blocked by the workspace dangerous-command guard (.claude/hooks/dangerous-patterns.txt). "
    "Matched pattern: rm -rf. Do not retry it or try to work around the guard; explain the block "
    "to the user instead."
)


def _tool(call_id: str, name: str, **args) -> dict:
    return {"type": "tool_use", "id": call_id, "name": name, "input": args}


async def test_tool_use_counts_a_guard_block_an_allow_list_refusal_and_the_named_tools(tmp_path):
    """Issue #225: tool use by tool, refusals by rule, skills, agents and scripts, from recorded stream-json lines."""
    scenario = [
        ASSISTANT(
            "m1",
            _tool("t1", "Bash", command="rm -rf build"),
            _tool("t2", "Bash", command="bash .claude/verify.sh --quick"),
            _tool("t3", "Skill", skill="verify-workspace"),
            _tool("t4", "Task", subagent_type="investigator", prompt="look"),
            _tool("t5", "Bash", command="npm install left-pad"),
        ),
        USER(
            {"type": "tool_result", "tool_use_id": "t1", "content": GUARD_BLOCK, "is_error": True},
            {"type": "tool_result", "tool_use_id": "t2", "content": "ok"},
            {"type": "tool_result", "tool_use_id": "t3", "content": "loaded"},
            {"type": "tool_result", "tool_use_id": "t4", "content": "done"},
            {
                "type": "tool_result",
                "tool_use_id": "t5",
                "content": "Permission to use Bash has been denied.",
                "is_error": True,
            },
        ),
        RESULT(
            permission_denials=[
                {
                    "tool_name": "Bash",
                    "tool_use_id": "t5",
                    "tool_input": {"command": "npm install left-pad"},
                }
            ]
        ),
    ]
    harness = ClaudeCodeHarness(install(tmp_path, scenario))
    inp, sink, _ = make_input(tmp_path)

    out = await harness.run(inp)
    sink.tool_use.allow_refused(out.permission_denials)

    assert sink.tool_use.snapshot() == {
        "calls": {"Bash": 3, "Skill": 1, "Task": 1},
        "errors": {"Bash": 2},
        "refused": {"guard:rm -rf": 1, "allow:Bash(npm)": 1},
        "skills": {"verify-workspace": 1},
        "agents": {"investigator": 1},
        "scripts": {".claude/verify.sh": 1},
    }


async def test_a_guard_block_and_an_allow_list_refusal_keep_their_input_and_message_as_examples(
    tmp_path,
):
    """Metrics story 6 (#194): the example refusals a job keeps for the run's workspace events."""
    scenario = [
        ASSISTANT(
            "m1",
            _tool("t1", "Bash", command="rm -rf build"),
            _tool("t2", "Bash", command="npm install left-pad"),
        ),
        USER(
            {"type": "tool_result", "tool_use_id": "t1", "content": GUARD_BLOCK, "is_error": True},
            {
                "type": "tool_result",
                "tool_use_id": "t2",
                "content": "Permission to use Bash has been denied.",
                "is_error": True,
            },
        ),
        RESULT(
            permission_denials=[
                {
                    "tool_name": "Bash",
                    "tool_use_id": "t2",
                    "tool_input": {"command": "npm install left-pad"},
                }
            ]
        ),
    ]
    harness = ClaudeCodeHarness(install(tmp_path, scenario))
    inp, sink, _ = make_input(tmp_path)

    out = await harness.run(inp)
    sink.tool_use.allow_refused(out.permission_denials)

    assert sink.tool_use.examples() == [
        {"rule": "guard:rm -rf", "input": "rm -rf build", "message": GUARD_BLOCK},
        {
            "rule": "allow:Bash(npm)",
            "input": "npm install left-pad",
            "message": "Permission to use Bash has been denied.",
        },
    ]


async def test_a_session_past_the_trace_cap_still_counts_every_call(tmp_path):
    reads = [
        ASSISTANT(f"m{i}", _tool(f"t{i}", "Read", file_path=f"src/f{i}.py")) for i in range(300)
    ]
    answers = [
        USER({"type": "tool_result", "tool_use_id": f"t{i}", "content": "x"}) for i in range(300)
    ]
    scenario = [e for pair in zip(reads, answers, strict=True) for e in pair] + [RESULT()]
    harness = ClaudeCodeHarness(install(tmp_path, scenario))
    inp, sink, _ = make_input(tmp_path)

    await harness.run(inp)

    assert len(sink.entries) == 500 and sink.tool_calls == 300
    assert sink.tool_use.snapshot()["calls"] == {"Read": 300}


async def test_a_result_line_without_permission_denials_marks_refusals_partial(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT()]))
    inp, sink, _ = make_input(tmp_path)

    out = await harness.run(inp)
    sink.tool_use.allow_refused(out.permission_denials)

    assert out.permission_denials is None
    assert sink.tool_use.snapshot()["refused_partial"] is True


async def test_an_empty_permission_denials_list_is_a_complete_count_of_none(tmp_path):
    harness = ClaudeCodeHarness(install(tmp_path, [RESULT(permission_denials=[])]))
    inp, sink, _ = make_input(tmp_path)

    out = await harness.run(inp)
    sink.tool_use.allow_refused(out.permission_denials)

    assert "refused_partial" not in sink.tool_use.snapshot()
