import asyncio
import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

from agent_runner.gitops import GitError, git
from agent_runner.harness import AdapterInput, AdapterOutput
from agent_runner.models import Failure, Usage
from agent_runner.trace import TraceEntry

_KEY_IN_TITLE = re.compile(r"^\s*([A-Z][A-Z0-9]*-[0-9]+)\b")


def _fake_figure(note: str = "") -> str:
    """A small draw.io flow for the canned shape session, with a person's note as one more label when they wrote one."""
    cells = [
        ("sender", "Sender", 40, 40, 120),
        ("proxy", "Signing proxy", 240, 40, 140),
        ("receiver", "Receiver", 460, 40, 120),
    ]
    xml = "".join(
        f'<mxCell id="{i}" value="{label}" style="rounded=1;whiteSpace=wrap;html=1;fillColor=#dae8fc;strokeColor=#6c8ebf;" '
        f'vertex="1" parent="1"><mxGeometry x="{x}" y="{y}" width="{w}" height="60" as="geometry"/></mxCell>'
        for i, label, x, y, w in cells
    )
    xml += "".join(
        f'<mxCell id="e{n}" style="endArrow=classic;html=1;" edge="1" parent="1" source="{a}" target="{b}">'
        '<mxGeometry relative="1" as="geometry"/></mxCell>'
        for n, (a, b) in enumerate((("sender", "proxy"), ("proxy", "receiver")))
    )
    if note:
        text = note.replace("&", "&amp;").replace("<", "&lt;").replace('"', "&quot;")
        xml += (
            f'<mxCell id="note" value="{text}" style="text;html=1;" vertex="1" parent="1">'
            '<mxGeometry x="40" y="140" width="540" height="30" as="geometry"/></mxCell>'
        )
    return (
        '<mxfile host="agent-lab"><diagram name="Signing flow" id="flow">'
        '<mxGraphModel dx="800" dy="400" grid="1" gridSize="10" page="1" pageWidth="700" pageHeight="300">'
        f'<root><mxCell id="0"/><mxCell id="1" parent="0"/>{xml}</root></mxGraphModel></diagram></mxfile>'
    )


_FAKE_VISUAL = (
    '<!doctype html><meta charset="utf-8"><style>body{margin:0;font:14px sans-serif;background:#fff;color:#111}'
    "</style><svg viewBox='0 0 240 70' width='100%'><rect x='5' y='15' width='70' height='40' fill='#cde'/>"
    "<rect x='165' y='15' width='70' height='40' fill='#dec'/>"
    "<path d='M75 35H165' stroke='#333' stroke-width='2'/>"
    "<text x='40' y='40' text-anchor='middle'>client</text>"
    "<text x='200' y='40' text-anchor='middle'>server</text></svg>\n"
)


# What a `sim:refusal` ticket's jobs try. The guard's text is deny-dangerous.sh's, naming a line of the workspace
# template's dangerous-patterns.txt.
GUARDED_COMMAND = "rm -rf --no-preserve-root build"
GUARD_MESSAGE = (
    "Blocked by the workspace dangerous-command guard (.claude/hooks/dangerous-patterns.txt). Matched pattern: "
    "--no-preserve-root. Do not retry it or try to work around the guard; explain the block to the user instead."
)
UNLISTED_COMMAND = "npm publish"


class FakeHarness:
    """Applies the canned patch for the ticket, with no model.

    The patch is found by ticket id, then by the key a seed title starts with (`HOOK-102: ...`), so live
    GitHub issues, mock issues and a file tracker share one patch per seed. A job on a branch that
    already has commits (rework, Extend) adds a note file quoting the feedback instead.

    A ticket labelled `sim:large` stands in for work that outgrows its budget. Its first job commits half of the
    work as work in progress and stops with `interrupted` and `reason: budget` having used its whole allowance, the
    result a gateway refusal gives a real harness. The next job on the branch (after Extend) commits the rest.

    A ticket labelled `sim:refusal` meets two refusals in each implement job, as Claude Code reports them: the
    workspace's dangerous-command guard blocks one command and the session's allow list refuses another.
    """

    def __init__(self, patch_dir: Path) -> None:
        self._patch_dir = patch_dir

    def _find_patch(self, ticket: dict) -> Path | None:
        names = [str(ticket.get("id", ""))]
        match = _KEY_IN_TITLE.match(str(ticket.get("title", "")))
        if match:
            names.append(match.group(1))
        for name in names:
            if (
                re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name)
                and (path := self._patch_dir / f"{name}.patch").is_file()
            ):
                return path
        return None

    @staticmethod
    def _traced(
        inp: AdapterInput,
        tool: str,
        category: str,
        summary: str,
        args: dict,
        result: str,
        ok: bool = True,
    ) -> int:
        """One tool call and its result, in the same neutral trace a real harness produces. Returns the call's seq."""
        seq = inp.trace(
            TraceEntry(kind="tool_call", tool=tool, category=category, summary=summary, args=args)
        )
        inp.trace(
            TraceEntry(
                kind="tool_result",
                tool=tool,
                category=category,
                summary=result,
                result=result,
                ok=ok,
                ref=seq,
            )
        )
        return seq

    @staticmethod
    def _shape_files(
        inp: AdapterInput, label: str, superpowers: bool = False, figures: bool = False
    ) -> dict[str, str]:
        """The files of a shape session: two decisions in the first round, and in a later round the ones a person answered
        are closed with their answer."""
        staged = inp.workspace / ".factory" / "answers.json"
        answers = {}
        note = ""
        if staged.is_file():
            body = json.loads(staged.read_text())
            for a in body["answers"]:
                answers[a["decision_id"]] = a.get("option_id") or a.get("text")
            note = " ".join(n["text"] for n in body.get("figure_notes", []))
        decisions = []
        # Rated so the engine's cut asks both: scores 40 and 12, and 12 is the floor.
        rated = {"d1": (5, 4, 4), "d2": (3, 2, 2)}
        for did, title in (("d1", "Where to sign"), ("d2", "Which header name")):
            option = {
                "id": did,
                "title": title,
                "why": "It changes the public contract.",
                "options": [
                    {"id": "a", "label": "Option A", "tradeoff": "Simpler"},
                    {"id": "b", "label": "Option B", "tradeoff": "More flexible"},
                ],
                "recommended": "a",
                "reason": "The signature is part of the public contract.",
                "ratings": dict(
                    zip(("impact", "undo_cost", "uncertainty"), rated[did], strict=True)
                ),
            }
            if did == "d1":
                option["visual"] = {"artifact": "visual-sign.html"}
                option["approaches"] = superpowers
            if did in answers:
                option.update(status="closed", answer=answers[did])
            else:
                option.update(status="open", answer=None)
            decisions.append(option)
        body = {
            "destination": f"Ship {label}",
            "decisions": decisions,
            "decided": [],
            "fog": [],
            "adr_candidates": [],
        }
        spec = (
            "---\nfactory:\n  domains: [backend]\n  profile: backend\n  hot_reload: false\n  needs: []\n"
            "  sensitivity: normal\n  validation: unit tests\n---\n\n"
            f"## Spec\n\nFake spec for {label}, with {len(answers)} answered decision(s).\n"
        )
        if superpowers:
            spec = spec.split("## Spec")[0] + (
                f"## Intent\n\nShip {label}.\n\n## Goals\n\n- Receivers can verify the sender.\n\n"
                "## Non-goals\n\n- No new key management.\n\n## Approaches considered\n\n"
                "Sign in the sender or at a proxy.\n\n"
                f"## Design\n\nFake design, with {len(answers)} answered decision(s).\n"
            )
        files = {
            "decisions.json": json.dumps(body),
            "spec.md": spec,
            "visual-sign.html": _FAKE_VISUAL,
        }
        if figures:
            body["figures"] = [{"id": "flow", "title": "How a message is signed"}]
            files["decisions.json"] = json.dumps(body)
            # A later round keeps the figure as it was drawn last, which the engine stages beside the answers.
            kept = inp.workspace / ".factory" / "figure-flow.drawio"
            if note or not kept.is_file():
                files["figure-flow.drawio"] = _fake_figure(note)
            else:
                files["figure-flow.drawio"] = kept.read_text()
        return files

    def _write_all(self, inp: AdapterInput, files: dict[str, str]) -> None:
        for name, text in files.items():
            rel = Path(inp.task.out_dir) / name
            self._write(inp.workspace / rel, text)
            self._traced(
                inp, "write_file", "write", f"Write {rel}", {"path": str(rel)}, f"wrote {rel}"
            )

    async def run(self, inp: AdapterInput) -> AdapterOutput:
        denials = (
            self._refusals(inp)
            if "sim:refusal" in _labels(inp.task.ticket) and not inp.task.read_only
            else None
        )
        out = await self._run(inp)
        return replace(
            out,
            workspace=fixture_build(inp.task.ticket),
            permission_denials=denials if denials is not None else out.permission_denials,
        )

    def _refusals(self, inp: AdapterInput) -> list[dict]:
        """Traces a guard block and an allow-list refusal, and returns the result line's `permission_denials`."""
        self._traced(
            inp,
            "Bash",
            "bash",
            f"Run {GUARDED_COMMAND}",
            {"command": GUARDED_COMMAND},
            GUARD_MESSAGE,
            ok=False,
        )
        seq = self._traced(
            inp,
            "Bash",
            "bash",
            f"Run {UNLISTED_COMMAND}",
            {"command": UNLISTED_COMMAND},
            "Permission to use Bash has been denied.",
            ok=False,
        )
        # Claude Code's denial names the call by its tool_use_id, which the claude adapter turns into the trace seq.
        return [
            {"tool_name": "Bash", "tool_input": {"command": UNLISTED_COMMAND}, "trace_seq": seq}
        ]

    async def _run(self, inp: AdapterInput) -> AdapterOutput:
        await asyncio.sleep(0)
        ticket, task = inp.task.ticket, inp.task
        label = ticket.get("key") or ticket.get("id") or "ticket"
        usage = Usage(requests=0, model="fake")
        if task.read_only and task.out_dir and task.prompt and "out/decisions.json" in task.prompt:
            self._write_all(
                inp,
                self._shape_files(
                    inp,
                    label,
                    "Spec template: superpowers spec" in (task.prompt or ""),
                    "figure-<id>.drawio" in (task.prompt or ""),
                ),
            )
            return AdapterOutput("done", "Wrote the spec files.", usage=usage, turns=1)
        if (
            task.read_only
            and task.out_dir
            and task.prompt
            and "out/investigation.md" in task.prompt
        ):
            sha = re.search(r"at commit ([0-9a-f]{7,64})", task.prompt)
            self._write_all(
                inp,
                {
                    "investigation.md": f"---\ntag: fake\nsize: small\nbase_sha: {sha.group(1) if sha else 'unknown'}\n"
                    f"candidates: []\n---\n\n## Findings\n\nFake investigation of {label}.\n\n## Unknowns\n\nNone.\n"
                },
            )
            return AdapterOutput("done", "Wrote the investigation.", usage=usage, turns=1)
        if task.read_only:
            plan = {
                "outcome": "plan",
                "plan_md": f"## Plan\n1. Implement {label}",
                "confidence": "medium",
            }
            return AdapterOutput("done", json.dumps(plan), usage=usage, turns=1)
        if _is_large(ticket):
            if task.branch_commits == 0:
                return await self._large_first(inp, label)
            if not task.feedback:
                return await self._large_rest(inp, label)
        if task.branch_commits > 0:
            note = Path("agent-notes") / f"rework-{task.branch_commits}.md"
            text = f"# Rework {task.branch_commits}\n\n{task.feedback or 'Continue from the earlier commits.'}\n"
            inp.progress({"turns": 1, "tokens_so_far": 0, "last_tool": "write_file"})
            self._write(inp.workspace / note, text)
            self._traced(
                inp, "write_file", "write", f"Write {note}", {"path": str(note)}, f"wrote {note}"
            )
            quoted = f" ({task.feedback})" if task.feedback else ""
            return AdapterOutput(
                "done",
                f"Reworked {label}{quoted}: added {note}.",
                usage=usage,
                log_tail=f"wrote {note}",
                turns=1,
            )
        patch = self._find_patch(ticket)
        if patch is None:
            note = Path("agent-notes") / f"{ticket.get('id', 'ticket')}.md"
            self._write(inp.workspace / note, f"# {ticket.get('title', label)}\n\n{task.plan_md}\n")
            self._traced(
                inp, "write_file", "write", f"Write {note}", {"path": str(note)}, f"wrote {note}"
            )
            return AdapterOutput(
                "done",
                f"No canned patch for {label}, so the plan was written to {note}.",
                usage=usage,
                log_tail="no patch",
                turns=1,
            )
        inp.progress({"turns": 1, "tokens_so_far": 0, "last_tool": "apply_patch"})
        try:
            await git(["apply", "--whitespace=nowarn", str(patch)], cwd=inp.workspace)
        except GitError as err:
            self._traced(
                inp,
                "apply_patch",
                "edit",
                f"Apply {patch.name}",
                {"patch": patch.name},
                str(err),
                ok=False,
            )
            return AdapterOutput(
                "failed",
                failure=Failure(
                    reason="harness_error",
                    message=f"canned patch {patch.name} does not apply: {err}",
                ),
                usage=usage,
                log_tail=str(err),
                turns=1,
            )
        self._traced(
            inp,
            "apply_patch",
            "edit",
            f"Apply {patch.name}",
            {"patch": patch.name},
            f"applied {patch.name}",
        )
        return AdapterOutput(
            "done",
            f"Applied the canned patch for {label} (fake harness).",
            usage=usage,
            log_tail=f"applied {patch.name}",
            turns=1,
        )

    async def _large_first(self, inp: AdapterInput, label: str) -> AdapterOutput:
        """Half of the work, then out of budget."""
        patch = self._find_patch(inp.task.ticket)
        if patch is not None and len(paths := _patch_paths(patch)) > 1:
            first = paths[: len(paths) // 2]
            args = ["apply", "--whitespace=nowarn", *(f"--include={p}" for p in first), str(patch)]
            inp.progress({"turns": 1, "tokens_so_far": 0, "last_tool": "apply_patch"})
            await git(args, cwd=inp.workspace)
            self._traced(
                inp,
                "apply_patch",
                "edit",
                f"Apply the first half of {patch.name}",
                {"patch": patch.name},
                f"applied {', '.join(first)}",
            )
        else:
            note = Path("agent-notes") / f"{inp.task.ticket.get('id', 'ticket')}-wip.md"
            self._write(
                inp.workspace / note, f"# {label}: work in progress\n\n{inp.task.plan_md}\n"
            )
            self._traced(
                inp, "write_file", "write", f"Write {note}", {"path": str(note)}, f"wrote {note}"
            )
        budget = inp.limits.max_tokens
        usage = Usage(
            input_tokens=budget * 9 // 10,
            output_tokens=budget - budget * 9 // 10,
            requests=1,
            model="fake",
        )
        failure = Failure(reason="budget", message="the job's token allowance is spent")
        return AdapterOutput(
            "interrupted",
            f"Stopped {label} at its token allowance with the work in progress.",
            failure=failure,
            usage=usage,
            turns=1,
        )

    async def _large_rest(self, inp: AdapterInput, label: str) -> AdapterOutput:
        """The other half, from the work in progress the first job pushed."""
        patch = self._find_patch(inp.task.ticket)
        usage = Usage(requests=0, model="fake")
        if patch is not None and len(paths := _patch_paths(patch)) > 1:
            first = paths[: len(paths) // 2]
            args = ["apply", "--whitespace=nowarn", *(f"--exclude={p}" for p in first), str(patch)]
            await git(args, cwd=inp.workspace)
            self._traced(
                inp,
                "apply_patch",
                "edit",
                f"Apply the rest of {patch.name}",
                {"patch": patch.name},
                f"applied the rest of {patch.name}",
            )
        else:
            note = Path("agent-notes") / f"{inp.task.ticket.get('id', 'ticket')}.md"
            self._write(inp.workspace / note, f"# {label}\n\n{inp.task.plan_md}\n")
            self._traced(
                inp, "write_file", "write", f"Write {note}", {"path": str(note)}, f"wrote {note}"
            )
        inp.progress({"turns": 1, "tokens_so_far": 0, "last_tool": "apply_patch"})
        return AdapterOutput(
            "done",
            f"Finished {label} from the work in progress (fake harness).",
            usage=usage,
            log_tail="finished",
            turns=1,
        )

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


_BUILD_LABEL = re.compile(r"sim:build-([a-z0-9][a-z0-9-]{0,39})")


def fixture_build(ticket: dict) -> dict:
    """The workspace build a fake job reports, so a mock-stack run has a project. A ticket label `sim:build-<name>`
    picks the build, and two names give two commits of the one project `fixture`, which seeds use to compare builds."""
    name = "default"
    for label in ticket.get("labels") or []:
        if match := _BUILD_LABEL.fullmatch(str(label)):
            name = match.group(1)
            break
    return {
        "layer": "fixture",
        "commit": hashlib.sha1(f"fixture-build-{name}".encode()).hexdigest(),
        "inventory": {
            "agents": ["observer", "worker"],
            "skills": [],
            "hook_scripts": ["deny-dangerous.sh"],
            "guard_patterns": 12,
            "scripts": ["preflight.sh"],
            "pipelines": [{"id": "default", "agents": ["worker"]}],
            "verify": ["npm test"],
        },
    }


def _labels(ticket: dict) -> list[str]:
    return [str(label) for label in ticket.get("labels") or []]


def _is_large(ticket: dict) -> bool:
    return "sim:large" in _labels(ticket)


def _patch_paths(patch: Path) -> list[str]:
    """The files a patch touches, in order. Only a patch of two or more files can be split into two jobs."""
    return list(
        dict.fromkeys(re.findall(r"^diff --git a/(\S+) b/", patch.read_text(), flags=re.MULTILINE))
    )
