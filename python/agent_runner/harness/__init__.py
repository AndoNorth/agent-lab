import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from agent_runner.models import Failure, Outcome, Usage
from agent_runner.trace import TraceEntry


@dataclass
class Task:
    ticket: dict
    plan_md: str
    feedback: str | None = None
    answers: list[dict] | None = None
    allow_questions: bool = False
    # Commits already on the branch ahead of the base, so an adapter can tell a first job from a rework.
    branch_commits: int = 0
    # When set it is the whole prompt, and `read_only` limits the session to the tools that cannot change a file.
    prompt: str | None = None
    read_only: bool = False
    # A folder of the workspace a read only session may also write files into, and nowhere else. None leaves the session
    # unable to write at all.
    out_dir: str | None = None
    # Run the workspace's preflight script instead of a model session. Only a harness that sets `runs_preflight` honours it.
    preflight: bool = False


@dataclass
class Limits:
    max_tokens: int
    timeout_s: float
    # A cap on model turns for harnesses that can enforce one. None leaves the session unbounded but for the timeout.
    max_turns: int | None = None


@dataclass
class AdapterInput:
    workspace: Path
    task: Task
    limits: Limits
    model: str
    base_url: str
    progress: Callable[[dict], None]
    # The only environment a harness process may be given. It holds no git token and no integration key.
    env: dict[str, str] = field(default_factory=dict)
    # Records one entry of the neutral tool-call trace and returns its seq. The runner numbers, bounds and redacts it.
    trace: Callable[[TraceEntry], int] = lambda entry: 0
    # The unprivileged (uid, gid) the harness process must run as, None to stay the runner's own user.
    run_as: tuple[int, int] | None = None
    # True when `base_url` is the inference gateway, which routes by the `provider/model` prefix, so the model is
    # sent whole. A model server reached directly only knows the bare id.
    via_gateway: bool = False
    # A Claude token redeemed for this job alone. It is kept out of `env` so the ambient-token guard stays unchanged.
    run_token: str | None = field(default=None, repr=False)
    claude_model: str | None = None
    # low, medium, high, xhigh or max, passed to `claude --effort`. None keeps the model's default.
    claude_effort: str | None = None
    # The directory inside the repo the run is scoped to (empty means the whole repo), and the repo files to read first.
    workdir: str = ""
    context: tuple[str, ...] = ()
    # The target's own check commands, each run from the repo root. hc_dispatch offers the ones that cover the run's folder to
    # a session that can run commands, in place of its fixed test command; the other harnesses ignore them.
    verify: tuple[str, ...] = ()
    # Every job of one run carries the same id, so a harness can tell a run's first job from its later ones.
    run_id: str = ""
    # `<run_id>-<step>-<n>`, the name of this one job. A retried attempt of a step reuses it.
    job_id: str = ""


@dataclass
class AdapterOutput:
    outcome: Outcome
    summary: str = ""
    questions: list[dict] | None = None
    failure: Failure | None = None
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = None
    log_tail: str = ""
    # Model round trips the harness made, for the "7 turns" line on the run page.
    turns: int = 0
    # The workspace build the job ran in (`.workspace-build.json`), for a harness that has an AI workspace. None otherwise.
    workspace: dict | None = None
    # The tool calls the allow list refused, from the session's result line. None when the line had no such field.
    permission_denials: list[dict] | None = None
    # The job's tool use, filled by the runner from the trace sink after the harness returns.
    tool_use: dict | None = None


class Harness(Protocol):
    """The adapter contract: edit `inp.workspace` and say what happened. Never touches git or the network."""

    async def run(self, inp: AdapterInput) -> AdapterOutput: ...


class HarnessUnavailable(RuntimeError):
    pass


def resolve_harness(name: str, canned_patch_dir: Path) -> Harness:
    """`fake` and `claude_code` are built in, `module:factory` is the extension point for anything else."""
    if name == "fake":
        from agent_runner.harness.fake import FakeHarness

        return FakeHarness(canned_patch_dir)
    if name == "claude_code":
        from agent_runner.harness.claude_code import ClaudeCodeHarness

        return ClaudeCodeHarness()
    if name == "tool_loop":
        # The spike showed Claude Code drives the default model, so the fallback loop was not built.
        raise HarnessUnavailable(
            "SFCT_HARNESS=tool_loop is not built, use SFCT_HARNESS=claude_code or SFCT_HARNESS=fake"
        )
    module, sep, factory = name.partition(":")
    if not sep or not module or not factory:
        raise HarnessUnavailable(f"SFCT_HARNESS={name!r} must be fake or module:factory")
    try:
        return getattr(importlib.import_module(module), factory)()
    except (ImportError, AttributeError) as err:
        raise HarnessUnavailable(f"SFCT_HARNESS={name!r} could not be loaded: {err}") from err
