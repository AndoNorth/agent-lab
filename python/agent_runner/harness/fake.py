import asyncio
import re
from pathlib import Path

from agent_runner.gitops import GitError, git
from agent_runner.harness import AdapterInput, AdapterOutput
from agent_runner.models import Failure, Usage

_KEY_IN_TITLE = re.compile(r"^\s*([A-Z][A-Z0-9]*-[0-9]+)\b")


class FakeHarness:
    """Applies the canned patch for the ticket, with no model.

    The patch is found by ticket id, then by the key a seed title starts with (`HOOK-102: ...`), so live
    GitHub issues, mock issues and a file tracker share one patch per seed. A job on a branch that
    already has commits (rework, Extend) adds a note file quoting the feedback instead.
    """

    def __init__(self, patch_dir: Path) -> None:
        self._patch_dir = patch_dir

    def _find_patch(self, ticket: dict) -> Path | None:
        names = [str(ticket.get("id", ""))]
        match = _KEY_IN_TITLE.match(str(ticket.get("title", "")))
        if match:
            names.append(match.group(1))
        for name in names:
            if re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name) and (path := self._patch_dir / f"{name}.patch").is_file():
                return path
        return None

    async def run(self, inp: AdapterInput) -> AdapterOutput:
        await asyncio.sleep(0)
        ticket, task = inp.task.ticket, inp.task
        label = ticket.get("key") or ticket.get("id") or "ticket"
        usage = Usage(requests=0, model="fake")
        if task.branch_commits > 0:
            note = Path("agent-notes") / f"rework-{task.branch_commits}.md"
            text = f"# Rework {task.branch_commits}\n\n{task.feedback or 'Continue from the earlier commits.'}\n"
            inp.progress({"turns": 1, "tokens_so_far": 0, "last_tool": "write_file"})
            self._write(inp.workspace / note, text)
            quoted = f" ({task.feedback})" if task.feedback else ""
            return AdapterOutput("done", f"Reworked {label}{quoted}: added {note}.", usage=usage, log_tail=f"wrote {note}")
        patch = self._find_patch(ticket)
        if patch is None:
            note = Path("agent-notes") / f"{ticket.get('id', 'ticket')}.md"
            self._write(inp.workspace / note, f"# {ticket.get('title', label)}\n\n{task.plan_md}\n")
            return AdapterOutput(
                "done", f"No canned patch for {label}, so the plan was written to {note}.", usage=usage, log_tail="no patch"
            )
        inp.progress({"turns": 1, "tokens_so_far": 0, "last_tool": "apply_patch"})
        try:
            await git(["apply", "--whitespace=nowarn", str(patch)], cwd=inp.workspace)
        except GitError as err:
            return AdapterOutput(
                "failed", failure=Failure(reason="harness_error", message=f"canned patch {patch.name} does not apply: {err}"),
                usage=usage, log_tail=str(err),
            )
        return AdapterOutput("done", f"Applied the canned patch for {label} (fake harness).", usage=usage, log_tail=f"applied {patch.name}")

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
