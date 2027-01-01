import asyncio
import json
import logging
import os
import shutil
import signal
from collections.abc import Sequence

from agent_runner.env import harness_home
from agent_runner.harness import AdapterInput, AdapterOutput, HarnessUnavailable
from agent_runner.models import Failure, Usage
from agent_runner.plan_prompt import format_answers
from agent_runner.trace import TraceEntry
from providers.model import resolve_model

log = logging.getLogger("agent_runner.claude_code")

# What the gateway puts in the message of a refusal, which Claude Code prints in its final result. A refusal is a 402
# so that Claude Code gives up at once, and these say why.
_GATEWAY_STOPS = {
    "[gateway:budget]": ("budget", "the job's token allowance is spent"),
    "[gateway:no_allowance]": ("budget", "the job has no token allowance"),
    "[gateway:rate_limit]": ("rate_limit", "the shared inference limit was reached"),
}
_UPSTREAM_TIMEOUT = "[gateway:upstream_timeout]"

# The agent edits files and runs the tests, and nothing else: no git, no network, no other shell command.
# `dontAsk` denies anything not listed, where the default `auto` mode adds a model-judged classifier request
# of about 32k tokens to every tool call, which a small local model cannot afford.
TEST_RULES = ("Bash(python -m pytest:*)", "Bash(python3 -m pytest:*)", "Bash(pytest:*)")
ALLOWED_TOOLS = ",".join(("Read,Edit,Write,Glob,Grep", *TEST_RULES))
# The command the prompt names, which TEST_RULES approves.
TEST_COMMAND = "python -m pytest -q"
READ_ONLY_TOOLS = "Read,Glob,Grep"
# Six tools and no slash commands cut the first prompt from 17k to about 5k tokens.
TOOLS = "Read,Edit,Write,Glob,Grep,Bash"
# A line of stream-json can hold a whole file, and asyncio's default limit is 64 KiB.
STREAM_LIMIT = 16 * 1024 * 1024
STDERR_TAIL = 4000
KILL_GRACE_S = 2.0

_CATEGORY = {
    "Read": "read",
    "Glob": "search",
    "Grep": "search",
    "Edit": "edit",
    "MultiEdit": "edit",
    "NotebookEdit": "edit",
    "Write": "write",
    "Bash": "bash",
}


def build_prompt(
    inp: AdapterInput, *, test_command: str | None = TEST_COMMAND, verify: Sequence[str] = ()
) -> str:
    """`verify` is the target's own check commands and, when given, replaces the one test command."""
    task = inp.task
    if task.prompt is not None:
        return task.prompt
    ticket = task.ticket
    criteria = "\n".join(f"- {c}" for c in ticket.get("acceptance_criteria") or [])
    parts = [
        "You are working in a checkout of a repository, in the current directory. Implement this ticket by editing the files.",
        f"Ticket {ticket.get('key') or ticket.get('id')}: {ticket.get('title', '')}\n\n{ticket.get('body') or ''}".strip(),
    ]
    if criteria:
        parts.append(f"Acceptance criteria:\n{criteria}")
    parts.append(f"Approved plan:\n{task.plan_md.strip()}")
    if task.branch_commits:
        parts.append(
            f"This branch already has {task.branch_commits} commit(s) of earlier work, so continue from the files as they are."
        )
    if task.feedback:
        parts.append(f"A reviewer asked for changes, address this:\n{task.feedback}")
    if task.answers:
        answered = format_answers(task.answers)
        parts.append(f"Answers to your earlier questions:\n{answered}")
    if verify:
        listed = "\n".join(f"- `{c}`" for c in verify)
        parts.append(
            "Before you finish, run the checks below that cover the files you changed, each exactly as written, "
            "and fix any failure you caused. Skip a check for a directory you did not change, and do not run one twice "
            f"without changing something:\n{listed}\n"
            "Do not run git. Make every test change the approved plan or the ticket asks for, "
            "and never weaken or delete a test only to hide a failure. Finish with a two or three sentence summary of what you changed."
        )
    elif test_command:
        parts.append(
            f"Run the tests with `{test_command}` and fix any failure you caused. Do not run git. Make every test change the approved plan or the ticket asks for, "
            "and never weaken or delete a test only to hide a failure. Finish with a two or three sentence summary of what you changed."
        )
    else:
        parts.append(
            "You cannot run commands. Make every test change the approved plan or the ticket asks for, and never weaken or delete a test only to hide a failure. Finish with a two or three sentence summary of what you changed."
        )
    return "\n\n".join(parts)


def _summary(tool: str, args: dict) -> str:
    if tool in ("Read", "Edit", "Write", "MultiEdit"):
        return f"{tool} {args.get('file_path', '')}"
    if tool in ("Glob", "Grep"):
        return f"{tool} {args.get('pattern', '')}"
    if tool == "Bash":
        return f"Bash: {args.get('command', '')}"
    first = next(iter(args.values()), "")
    return f"{tool} {first}"


def _text_of(content) -> str:
    """A tool result is a string or a list of blocks."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict))
    return json.dumps(content, default=str)


class ClaudeCodeHarness:
    """Runs `claude -p` in the workspace and maps its stream-json events onto the neutral trace.

    It talks to a model server through ANTHROPIC_BASE_URL (Ollama's Anthropic endpoint, or the gateway), with a
    placeholder key for a local model. It never touches git or the network itself, and the runner has already
    given it an environment with no token.
    """

    def __init__(self, binary: str | None = None) -> None:
        self._binary = binary or os.environ.get("SFCT_CLAUDE_BIN", "claude")
        if shutil.which(self._binary) is None:
            raise HarnessUnavailable(
                f"SFCT_HARNESS=claude_code needs the claude CLI, and {self._binary!r} is not on PATH"
            )

    def command(self, inp: AdapterInput) -> list[str]:
        model = resolve_model(inp.model, {})
        allowed = READ_ONLY_TOOLS if inp.task.read_only else ALLOWED_TOOLS
        tools = READ_ONLY_TOOLS if inp.task.read_only else TOOLS
        if inp.task.read_only and inp.task.out_dir:
            # Claude Code applies an Edit rule to Write too. A `./` path is taken from the session's folder.
            tools += ",Write"
            allowed += f",Edit(./{inp.task.out_dir}/**)"
        cmd = [
            self._binary,
            "-p",
            "--output-format",
            "stream-json",
            "--verbose",
            "--model",
            self._model_name(inp),
            "--allowedTools",
            allowed,
            "--permission-mode",
            "dontAsk",
            "--disable-slash-commands",
            "--tools",
            tools,
            "--no-session-persistence",
        ]
        if model.provider == "anthropic":
            cmd += ["--effort", "low"]
        return cmd

    @staticmethod
    def _model_name(inp: AdapterInput) -> str:
        return inp.model if inp.via_gateway else resolve_model(inp.model, {}).model

    def environment(self, inp: AdapterInput) -> dict[str, str]:
        model = self._model_name(inp)
        return {
            **inp.env,
            "CLAUDE_CONFIG_DIR": str(harness_home(inp.workspace) / ".claude"),
            # Side requests (titles, summaries) must not name a Claude model the server does not have.
            "ANTHROPIC_MODEL": model,
            "ANTHROPIC_DEFAULT_HAIKU_MODEL": model,
            "ANTHROPIC_DEFAULT_SONNET_MODEL": model,
            "ANTHROPIC_DEFAULT_OPUS_MODEL": model,
            "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
            "DISABLE_AUTOUPDATER": "1",
        }

    async def run(self, inp: AdapterInput) -> AdapterOutput:
        extra = {}
        home = harness_home(inp.workspace)
        home.mkdir(parents=True, exist_ok=True)
        if inp.run_as is not None:
            extra = {"user": inp.run_as[0], "group": inp.run_as[1], "extra_groups": []}
            os.chown(home, *inp.run_as)
        try:
            proc = await asyncio.create_subprocess_exec(
                *self.command(inp),
                cwd=inp.workspace,
                env=self.environment(inp),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=STREAM_LIMIT,
                start_new_session=True,
                **extra,
            )
        except OSError as err:
            return _failed("harness_error", f"could not start {self._binary}: {err}")
        stderr: list[str] = []
        drain = asyncio.create_task(_drain(proc.stderr, stderr))
        state = _Stream(inp)
        try:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(build_prompt(inp).encode())
            await proc.stdin.drain()
            proc.stdin.close()
            async for line in proc.stdout:
                state.feed(line)
            code = await proc.wait()
            await drain
        except BaseException:
            # A cancel or a timeout: the whole process group goes, so a test run the agent started dies with it.
            await _kill_group(proc)
            drain.cancel()
            raise
        return state.finish(code, "".join(stderr)[-STDERR_TAIL:], inp)


async def _drain(stream, sink: list[str]) -> None:
    async for chunk in stream:
        sink.append(chunk.decode(errors="replace"))
        if sum(map(len, sink)) > 4 * STDERR_TAIL:
            del sink[: len(sink) // 2]


async def _kill_group(proc: asyncio.subprocess.Process) -> None:
    """Ends the harness and everything it started. A signal that is not allowed is logged and never waited on forever."""
    if proc.returncode is not None:
        return
    for sig, grace in ((signal.SIGTERM, KILL_GRACE_S), (signal.SIGKILL, KILL_GRACE_S * 2)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            return
        except PermissionError as err:
            log.error(
                "cannot signal the harness process group %d (%s): the runner needs CAP_KILL to stop a harness it runs as another user",
                proc.pid,
                err,
            )
            return
        try:
            await asyncio.wait_for(asyncio.shield(proc.wait()), grace)
            return
        except TimeoutError:
            continue
    log.error("the harness process group %d did not exit after SIGKILL", proc.pid)


def _failed(reason: str, message: str, **kwargs) -> AdapterOutput:
    return AdapterOutput("failed", failure=Failure(reason=reason, message=message), **kwargs)


class _Stream:
    """Turns Claude Code's event stream into trace entries and, at the end, the adapter output."""

    def __init__(self, inp: AdapterInput) -> None:
        self._inp = inp
        self._calls: dict[str, tuple[int, str]] = {}  # tool_use id -> (trace seq, tool name)
        self._messages: dict[str, int] = {}  # assistant message id -> tokens seen
        self._result: dict | None = None
        self._retries = 0
        self._model = ""

    @property
    def result(self) -> dict | None:
        return self._result

    @property
    def model(self) -> str:
        """The model id the session's init event names, which Claude Code resolved from the alias it was given
        (`haiku` is `claude-haiku-5-5` on 2.1.301), or empty when it named none."""
        return self._model

    def feed(self, raw: bytes) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        kind = event.get("type")
        if kind == "assistant":
            self._assistant(event.get("message") or {})
        elif kind == "user":
            self._user(event.get("message") or {})
        elif kind == "result":
            self._result = event
        elif kind == "system" and event.get("subtype") == "api_retry":
            self._retries += 1
        elif kind == "system" and event.get("subtype") == "init":
            model = event.get("model")
            self._model = model if isinstance(model, str) else ""

    def _assistant(self, message: dict) -> None:
        usage = message.get("usage") or {}
        if message.get("id"):
            self._messages[message["id"]] = (usage.get("input_tokens") or 0) + (
                usage.get("output_tokens") or 0
            )
        last_tool = None
        for block in message.get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use":
                tool, args = block.get("name", "tool"), block.get("input") or {}
                seq = self._inp.trace(
                    TraceEntry(
                        kind="tool_call",
                        tool=tool,
                        category=_CATEGORY.get(tool, "other"),
                        summary=_summary(tool, args),
                        args=args,
                    )
                )
                self._calls[block.get("id", "")] = (seq, tool)
                last_tool = tool
            elif block.get("type") == "text" and (block.get("text") or "").strip():
                text = block["text"].strip()
                self._inp.trace(TraceEntry(kind="text", summary=text.splitlines()[0], result=text))
        self._inp.progress(
            {
                "turns": len(self._messages),
                "tokens_so_far": sum(self._messages.values()),
                "last_tool": last_tool,
            }
        )

    def _user(self, message: dict) -> None:
        content = message.get("content")
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict) or block.get("type") != "tool_result":
                continue
            seq, tool = self._calls.get(block.get("tool_use_id", ""), (None, None))
            text = _text_of(block.get("content"))
            ok = not block.get("is_error")
            self._inp.trace(
                TraceEntry(
                    kind="tool_result",
                    tool=tool,
                    category=_CATEGORY.get(tool or "", "other"),
                    summary=text.strip().splitlines()[0] if text.strip() else "(no output)",
                    result=text,
                    ok=ok,
                    ref=seq,
                )
            )

    def _traced_denial(self, denial) -> dict:
        """The denial with the trace seq of the call it refused, so the trace's refusal example can quote its result."""
        if not isinstance(denial, dict):
            return {}
        seq, _ = self._calls.get(str(denial.get("tool_use_id") or ""), (None, None))
        return {**denial, "trace_seq": seq} if seq is not None else denial

    def finish(self, code: int, stderr_tail: str, inp: AdapterInput) -> AdapterOutput:
        result = self._result
        if result is None:
            message = stderr_tail.strip() or f"claude exited with status {code} and no result"
            return _failed(
                "harness_error", message, log_tail=stderr_tail, turns=len(self._messages)
            )
        usage_raw = result.get("usage") or {}
        usage = Usage(
            input_tokens=usage_raw.get("input_tokens") or 0,
            output_tokens=usage_raw.get("output_tokens") or 0,
            cache_read_tokens=usage_raw.get("cache_read_input_tokens") or 0,
            cache_creation_tokens=usage_raw.get("cache_creation_input_tokens") or 0,
            requests=len(self._messages),
            model=inp.model,
        )
        provider = resolve_model(inp.model, {}).provider
        # Claude Code prices an unknown model at a made-up rate, so only a hosted model reports a cost.
        cost = result.get("total_cost_usd") if provider == "anthropic" else None
        summary = (result.get("result") or "").strip()
        turns = result.get("num_turns") or len(self._messages)
        tail = "\n".join(filter(None, [summary[-1500:], stderr_tail[-500:]]))
        denials = result.get("permission_denials")
        denials = [self._traced_denial(d) for d in denials] if isinstance(denials, list) else None
        if code != 0 or result.get("is_error"):
            reason_text = (
                summary or stderr_tail.strip() or f"claude ended with {result.get('subtype')}"
            )
            seen = f"{summary}\n{stderr_tail}"
            for sentinel, (reason, message) in _GATEWAY_STOPS.items():
                if sentinel in seen:
                    # Not a fault: the run can carry on once a person extends the budget or the limit has cleared.
                    return AdapterOutput(
                        "interrupted",
                        failure=Failure(reason=reason, message=message),
                        usage=usage,
                        cost_usd=cost,
                        log_tail=tail,
                        turns=turns,
                        permission_denials=denials,
                    )
            if _UPSTREAM_TIMEOUT in seen:
                return _failed(
                    "harness_error",
                    "the model server stopped answering and the gateway cut the call",
                    usage=usage,
                    cost_usd=cost,
                    log_tail=tail,
                    turns=turns,
                    permission_denials=denials,
                )
            return _failed(
                "harness_error",
                reason_text,
                usage=usage,
                cost_usd=cost,
                log_tail=tail,
                turns=turns,
                permission_denials=denials,
            )
        if self._retries:
            log.info("claude retried %d model call(s)", self._retries)
        return AdapterOutput(
            "done",
            summary or "The agent finished without a summary.",
            usage=usage,
            cost_usd=cost,
            log_tail=tail,
            turns=turns,
            permission_denials=denials,
        )
