"""The baseline of a run's base commit: the target's verify commands run once on the pinned commit, with no model.

A later check can then tell what the base already had wrong from what a run broke. Only a baseline whose every command
finished (it passed or failed on its own) is `complete`. One that timed out, was killed or could not start is
`incomplete`: it is shown, and it is never cached, so the next run measures again instead of trusting it.
"""

import asyncio
import contextlib
import hashlib
import json
import os
import signal
import time
from pathlib import Path

# A shell that cannot find or run the command exits with one of these, so the check never ran.
_NOT_RUN = (126, 127)
# What a check keeps of its output: the end holds the failing summary of most test runners.
OUTPUT_TAIL = 2000


def commands_hash(commands: tuple[str, ...]) -> str:
    """Identifies the command set, in order, so a changed list never reuses another list's baseline."""
    return hashlib.sha256(json.dumps(list(commands)).encode()).hexdigest()[:16]


def cache_path(root: Path, target: str, base_sha: str, digest: str) -> Path:
    return root / "baselines" / f"{target}-{base_sha}-{digest}.json"


def read_cache(path: Path) -> dict | None:
    try:
        record = json.loads(path.read_text())
    except (FileNotFoundError, ValueError):
        return None
    return record if isinstance(record, dict) and record.get("status") == "complete" else None


def write_cache(path: Path, record: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(record))
    tmp.replace(path)


async def run_check(command: str, cwd: Path, env: dict[str, str], timeout_s: float) -> dict:
    """One command through a shell in `cwd`. `result` is pass, fail (it ran and exited non-zero), crash (killed by a
    signal, or the shell could not run it) or timeout. The whole process group is killed on a timeout."""
    started = time.monotonic()
    proc = await asyncio.create_subprocess_shell(
        command,
        cwd=cwd,
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout_s)
        timed_out = False
    except TimeoutError:
        timed_out = True
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGKILL)
        out, _ = await proc.communicate()
    code = proc.returncode
    if timed_out:
        result = "timeout"
    elif code == 0:
        result = "pass"
    elif code is None or code < 0 or code in _NOT_RUN:
        result = "crash"
    else:
        result = "fail"
    return {
        "label": command,
        "command": command,
        "exit_code": code,
        "result": result,
        "duration_s": round(time.monotonic() - started, 2),
        "output_tail": out.decode(errors="replace")[-OUTPUT_TAIL:],
    }


def record(
    *,
    target: str,
    base_sha: str,
    commands: tuple[str, ...],
    checks: list[dict],
    started_at: float,
    finished_at: float,
) -> dict:
    """The `baseline.json` body. `red` counts the checks that ran and failed."""
    incomplete = any(c["result"] in ("crash", "timeout") for c in checks)
    return {
        "target": target,
        "base_sha": base_sha,
        "commands_hash": commands_hash(commands),
        "status": "incomplete" if incomplete else "complete",
        "started_at": started_at,
        "finished_at": finished_at,
        "red": sum(1 for c in checks if c["result"] == "fail"),
        "checks": checks,
        "reused": False,
    }


def head(body: dict) -> dict:
    """What the workflow reads of a stored baseline without fetching it."""
    return {
        "status": body["status"],
        "red": body["red"],
        "total": len(body["checks"]),
        "reused": body["reused"],
        "failing": [c["label"] for c in body["checks"] if c["result"] != "pass"],
    }
