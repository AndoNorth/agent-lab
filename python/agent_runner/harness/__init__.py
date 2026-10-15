import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from agent_runner.models import Failure, Outcome, Usage


@dataclass
class Task:
    ticket: dict
    plan_md: str
    feedback: str | None = None
    answers: list[dict] | None = None
    allow_questions: bool = False
    # Commits already on the branch ahead of the base, so an adapter can tell a first job from a rework.
    branch_commits: int = 0


@dataclass
class Limits:
    max_tokens: int
    timeout_s: float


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


@dataclass
class AdapterOutput:
    outcome: Outcome
    summary: str = ""
    questions: list[dict] | None = None
    failure: Failure | None = None
    usage: Usage = field(default_factory=Usage)
    cost_usd: float | None = None
    log_tail: str = ""


class Harness(Protocol):
    """The adapter contract: edit `inp.workspace` and say what happened. Never touches git or the network."""

    async def run(self, inp: AdapterInput) -> AdapterOutput: ...


class HarnessUnavailable(RuntimeError):
    pass


_NOT_YET = ("claude_code", "tool_loop")


def resolve_harness(name: str, canned_patch_dir: Path) -> Harness:
    """`fake` is built in, `module:factory` is the extension point for anything else."""
    if name == "fake":
        from agent_runner.harness.fake import FakeHarness

        return FakeHarness(canned_patch_dir)
    if name in _NOT_YET:
        raise HarnessUnavailable(f"HARNESS={name} arrives with the real agent harness slice, use HARNESS=fake for now")
    module, sep, factory = name.partition(":")
    if not sep or not module or not factory:
        raise HarnessUnavailable(f"HARNESS={name!r} must be fake or module:factory")
    try:
        return getattr(importlib.import_module(module), factory)()
    except (ImportError, AttributeError) as err:
        raise HarnessUnavailable(f"HARNESS={name!r} could not be loaded: {err}") from err
