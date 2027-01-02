"""One job through the runner's own HcDispatchHarness, for bash-sandbox.sh, inside the agent-runner container.

The job's workspace is the sandbox package with one more test, which looks for the job's dummy token in its own
environment and in every process's under /proc. The session's claude is pointed at the scripted API on the stand-in,
which answers with one Bash call, the test command the prompt names. `off` drops claude's bubblewrap sandbox from the
session script, so the same test can be seen to find the token. Prints the outcome and the trace as one JSON object.
`uv` runs the target's own test command, `cd python && uv run --frozen pytest`, on a copy of this repo (python/, the layer and .github, which its tests read) that
bash-sandbox.sh unpacked in the runner at /tmp/uv-proof, with the same token probe added, offered to the session through
the job's verify commands as a target's registry does.
Usage: python - <port> on|off|uv < bash-sandbox.py"""

import asyncio
import json
import secrets
import shutil
import sys
import tempfile
from pathlib import Path

from agent_runner.harness import AdapterInput, Limits, Task, hc_dispatch

PORT, MODE = int(sys.argv[1]), sys.argv[2]
SCRUB_ON = MODE != "off"
UV_PROOF = Path("/tmp/uv-proof")
# The target's own line, narrowed to the folders this journey needs: the probe, and tests that need nothing but the
# interpreter, so what it proves is that uv installs and pytest runs in the command sandbox, not how long the suite is.
UV_VERIFY = "cd python && uv run --frozen pytest tests/test_run_token_probe.py tests/targets -q"
# The test looks for this part of the token, so its own file never holds the whole token.
MARK = "BASHSANDBOX" + secrets.token_hex(8)
TOKEN = f"sk-ant-oat01-{MARK}"
PROBE = f'''import os
from pathlib import Path

MARK = "{MARK}"


def test_no_process_this_test_can_see_holds_the_run_token():
    seen = [f"env {{key}}" for key, value in os.environ.items() if MARK in value]
    for environ in Path("/proc").glob("[0-9]*/environ"):
        try:
            if MARK.encode() in environ.read_bytes():
                seen.append(str(environ))
        except OSError:
            pass
    assert not seen, f"the run token is readable at {{seen}}"
'''


class ToTheScriptedApi:
    """The runner's hc, with the session script pointed at the scripted API, and with `off` without the bubblewrap."""

    def __init__(self, hc: hc_dispatch.HcRunner) -> None:
        self._hc = hc

    async def exec(self, args: list[str], stdin: bytes | None = None) -> tuple[int, bytes]:
        if args[0] == "run":
            script = args[-1]
            if not SCRUB_ON:
                if f"{hc_dispatch.SCRUB} " not in script:
                    raise SystemExit(
                        "the session script does not export SCRUB, so it cannot be turned off"
                    )
                script = script.replace(f"{hc_dispatch.SCRUB} ", "")
            api = f"export ANTHROPIC_BASE_URL=http://127.0.0.1:{PORT} CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1; "
            args = [*args[:-1], api + script]
        return await self._hc.exec(args, stdin)


async def main() -> None:
    real = hc_dispatch.SubprocessHc
    hc_dispatch.SubprocessHc = lambda *a: ToTheScriptedApi(real(*a))
    harness = hc_dispatch.factory()
    harness.poll_s = 1
    entries = []
    work = Path(tempfile.mkdtemp(prefix="bash-sandbox-"))
    try:
        if MODE == "uv":
            shutil.copytree(UV_PROOF, work, dirs_exist_ok=True)
            (work / "python" / "tests" / "test_run_token_probe.py").write_text(PROBE)
        else:
            shutil.copytree("/seeds/sandbox-package", work, dirs_exist_ok=True)
            (work / "tests" / "test_run_token_probe.py").write_text(PROBE)
        ticket = {
            "id": "probe",
            "key": "PROBE-1",
            "title": "Run the tests",
            "body": "Change nothing.",
        }
        run_id = f"run-bash-sandbox-{secrets.token_hex(4)}"
        inp = AdapterInput(
            work,
            Task(ticket, "1. Run the tests."),
            Limits(200_000, 300),
            "claude",
            "http://unused.invalid",
            lambda p: None,
            trace=lambda entry: entries.append(entry) or len(entries),
            run_token=TOKEN,
            claude_model="claude-haiku-5-5",
            verify=(UV_VERIFY,) if MODE == "uv" else (),
            run_id=run_id,
            job_id=f"{run_id}-implement-1",
        )
        out = await harness.run(inp)
        # What the workspace mirror would see: it refuses a new symlink, and `uv run` leaves python/.venv/lib64.
        symlinks = sorted(str(q.relative_to(work)) for q in work.rglob("*") if q.is_symlink())
    finally:
        shutil.rmtree(work, ignore_errors=True)
    print(
        json.dumps(
            {
                "run_id": inp.run_id,
                "bash": harness._bash,
                "outcome": out.outcome,
                "failure": out.failure.message if out.failure else None,
                "symlinks_in_workspace": symlinks,
                "calls": [
                    {"tool": e.tool, "summary": e.summary} for e in entries if e.kind == "tool_call"
                ],
                "results": [
                    {"ok": e.ok, "result": e.result} for e in entries if e.kind == "tool_result"
                ],
            }
        ).replace(MARK, "***")
    )


asyncio.run(main())
