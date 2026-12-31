"""The host sampler: reads the lab host's CPU and memory and the factory's share, and reports to the wrapper.

It runs on the lab host, outside the wrapper's container, because the scopes and worktrees it measures are the host's.
Every 15 seconds it reads the whole computer, then each `sfct-*` scope (or, where no scope was made, each process
working inside the factory's worktree folder), and posts one report to `POST /metrics/samples`. It also reads the
host's local Claude Code session logs for token counts only. The method, the names and the rules are in
docs/system-design/metrics.md, "The dispatch pattern" and "1. Resources".

    python -m ticket_agent.sampler            # runs until stopped, needs SFCT_WRAPPER_URL and SFCT_INTEGRATION_KEY
"""

import argparse
import asyncio
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

import httpx

log = logging.getLogger("sampler")

INTERVAL_S = 15
# `sfct-<job_id>-<attempt>.scope`, where `<job_id>` is `<run_id>-<step>-<n>` and `<attempt>` is 4 hex characters.
SCOPE = re.compile(r"sfct-(run-.+?-[0-9a-f]{8})-[a-z_]+-\d+-[0-9a-f]{4}\.scope")
RUN_FOLDER = re.compile(r"run-.+-[0-9a-f]{8}")
# Claude Code writes one line per streamed chunk of a message, so a message id is counted once.
SEEN_LIMIT = 200_000


def run_id_of_scope(name: str) -> str | None:
    found = SCOPE.fullmatch(name)
    return found.group(1) if found else None


def run_id_of_folder(path: str, root: str) -> str | None:
    """The run a working folder belongs to: the first folder under the factory's worktree folder, which is the run id."""
    try:
        parts = Path(path).relative_to(root).parts
    except ValueError:
        return None
    return parts[0] if parts and RUN_FOLDER.fullmatch(parts[0]) else None


def read_host(proc: str = "/proc") -> dict:
    """Cumulative CPU jiffies (busy and total) and memory in bytes of the whole computer."""
    fields = Path(proc, "stat").read_text().splitlines()[0].split()[1:]
    jiffies = [int(f) for f in fields]
    idle = jiffies[3] + (jiffies[4] if len(jiffies) > 4 else 0)
    total = sum(jiffies[:8])
    meminfo = {}
    for line in Path(proc, "meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        meminfo[key] = int(rest.split()[0]) * 1024
    return {
        "busy": total - idle,
        "total": total,
        "mem_total": meminfo["MemTotal"],
        "mem_used": meminfo["MemTotal"] - meminfo["MemAvailable"],
    }


def read_scopes(cgroup_root: str) -> dict[str, dict]:
    """Every `sfct-*` scope under the cgroup tree: its cumulative CPU microseconds and current memory."""
    found: dict[str, dict] = {}
    root = Path(cgroup_root)
    if not root.is_dir():
        return found
    for path in root.rglob("sfct-*.scope"):
        try:
            usage = next(
                int(line.split()[1])
                for line in (path / "cpu.stat").read_text().splitlines()
                if line.startswith("usage_usec")
            )
            memory = int((path / "memory.current").read_text())
        except (OSError, ValueError, StopIteration):
            continue
        found[path.name] = {"cpu_us": usage, "mem": memory}
    return found


def read_workdirs(
    proc: str, worktrees: str, page_size: int, hz: int
) -> dict[tuple[str, int], dict]:
    """Every process whose working folder is under the factory's worktrees, keyed by run id and pid."""
    found: dict[tuple[str, int], dict] = {}
    for entry in Path(proc).iterdir():
        if not entry.name.isdigit():
            continue
        try:
            run_id = run_id_of_folder(os.readlink(entry / "cwd"), worktrees)
            if run_id is None:
                continue
            # The command name may hold spaces and brackets, so the numbers are read after its closing bracket.
            after = (entry / "stat").read_text().rsplit(")", 1)[1].split()
            cpu_us = (int(after[11]) + int(after[12])) * 1_000_000 // hz
            rss = int((entry / "statm").read_text().split()[1]) * page_size
        except (OSError, ValueError, IndexError):
            continue
        found[(run_id, int(entry.name))] = {"cpu_us": cpu_us, "mem": rss}
    return found


class ClaudeLogs:
    """Token counts from the host's local Claude Code session logs, never their text.

    Sessions inside the factory's worktrees are left out, because the factory's own tokens come from its step rows.
    The logs' format is not promised, so anything unreadable marks the answer partial.
    """

    def __init__(self, root: str, worktrees: str, backfill_s: int = 86_400) -> None:
        self._root = Path(root)
        self._worktrees = worktrees
        self._backfill_s = backfill_s
        self._offsets: dict[Path, int] = {}
        self._seen: set[str] = set()
        self._started = False

    def scan(self, now: float) -> dict:
        """The tokens first seen since the last scan, by the hour they were written, and whether any part was unread."""
        buckets: dict[int, int] = {}
        partial = False
        if not self._root.is_dir():
            return {"buckets": [], "partial": True}
        floor = now - self._backfill_s
        for path in self._root.rglob("*.jsonl"):
            try:
                size = path.stat().st_size
                start = self._offsets.get(path, 0)
                if not self._started and path.stat().st_mtime < floor:
                    self._offsets[path] = size
                    continue
                if size < start:
                    start = 0
                with path.open("rb") as fh:
                    fh.seek(start)
                    data = fh.read()
                # A line still being written is read again on the next scan.
                end = data.rfind(b"\n") + 1
                self._offsets[path] = start + end
                for line in data[:end].splitlines():
                    partial |= self._count(line, floor, buckets)
            except OSError:
                partial = True
        self._started = True
        return {
            "buckets": [{"hour_ts": h, "tokens": n} for h, n in sorted(buckets.items())],
            "partial": partial,
        }

    def _count(self, line: bytes, floor: float, buckets: dict[int, int]) -> bool:
        """Adds one log line's tokens to its hour. Returns True when the line looked like usage but was unreadable."""
        if b'"usage"' not in line:
            return False
        try:
            entry = json.loads(line)
        except ValueError:
            return True
        if entry.get("type") != "assistant":
            return False
        message = entry.get("message") or {}
        usage = message.get("usage")
        if not isinstance(usage, dict) or not isinstance(usage.get("output_tokens"), int):
            return True
        if run_id_of_folder(str(entry.get("cwd") or ""), self._worktrees):
            return False
        key = f"{message.get('id')}/{entry.get('requestId')}"
        if key in self._seen:
            return False
        try:
            at = datetime.fromisoformat(str(entry["timestamp"]).replace("Z", "+00:00")).timestamp()
        except (KeyError, ValueError):
            return True
        if at < floor:
            return False
        if len(self._seen) >= SEEN_LIMIT:
            self._seen.clear()
        self._seen.add(key)
        hour = int(at // 3600) * 3600
        buckets[hour] = (
            buckets.get(hour, 0) + int(usage.get("input_tokens") or 0) + usage["output_tokens"]
        )
        return False


class Sampler:
    """Turns two readings of the host into a report: CPU as a percent of the whole computer, memory in bytes."""

    def __init__(
        self,
        *,
        worktrees: str,
        cgroup_root: str = "/sys/fs/cgroup",
        proc: str = "/proc",
        claude_logs: str | None = None,
        clock=time.time,
    ) -> None:
        self._worktrees = worktrees
        self._cgroup_root = cgroup_root
        self._proc = proc
        self._clock = clock
        self._claude = ClaudeLogs(claude_logs, worktrees) if claude_logs else None
        self._page = os.sysconf("SC_PAGE_SIZE")
        self._hz = os.sysconf("SC_CLK_TCK")
        self._prev: dict | None = None

    def _read(self) -> dict:
        return {
            "at": self._clock(),
            "host": read_host(self._proc),
            "scopes": read_scopes(self._cgroup_root),
            "workdirs": read_workdirs(self._proc, self._worktrees, self._page, self._hz),
        }

    def sample(self) -> dict | None:
        """The report since the last call, or None on the first call, which only takes the baseline."""
        now = self._read()
        before, self._prev = self._prev, now
        if before is None:
            return None
        elapsed = max(now["at"] - before["at"], 0.001)
        capacity_us = elapsed * 1_000_000 * (os.cpu_count() or 1)

        def pct(delta_us: int) -> float:
            return round(min(max(delta_us, 0) / capacity_us * 100, 100.0), 3)

        host_total = now["host"]["total"] - before["host"]["total"]
        host_busy = now["host"]["busy"] - before["host"]["busy"]
        scopes = []
        for name, cur in now["scopes"].items():
            old = before["scopes"].get(name)
            # A scope the last reading did not see started since, and its counters began at zero.
            scopes.append(
                {
                    "scope": name,
                    "run_id": run_id_of_scope(name),
                    "method": "scope",
                    "cpu_pct": pct(cur["cpu_us"] - (old["cpu_us"] if old else 0)),
                    "mem_bytes": cur["mem"],
                }
            )
        # A scope's processes are not counted twice: a worktree match is only the fallback for a run with no scope.
        scoped_runs = {s["run_id"] for s in scopes}
        per_run: dict[str, dict] = {}
        for (run_id, pid), cur in now["workdirs"].items():
            if run_id in scoped_runs:
                continue
            old = before["workdirs"].get((run_id, pid))
            row = per_run.setdefault(run_id, {"cpu_us": 0, "mem": 0})
            # A process the last reading did not see started since, so all its CPU time is new.
            row["cpu_us"] += cur["cpu_us"] - (old["cpu_us"] if old else 0)
            row["mem"] += cur["mem"]
        for run_id, row in sorted(per_run.items()):
            scopes.append(
                {
                    "scope": f"workdir:{run_id}",
                    "run_id": run_id,
                    "method": "workdir",
                    "cpu_pct": pct(row["cpu_us"]),
                    "mem_bytes": row["mem"],
                }
            )
        report = {
            "at": now["at"],
            "host": {
                "method": "proc",
                "cpu_pct": round(100 * host_busy / host_total, 3) if host_total > 0 else 0.0,
                "mem_bytes": now["host"]["mem_used"],
                "mem_total_bytes": now["host"]["mem_total"],
            },
            "scopes": scopes,
        }
        if self._claude is not None:
            report["claude"] = self._claude.scan(now["at"])
        return report


async def run(wrapper_url: str, key: str, sampler: Sampler, interval_s: float = INTERVAL_S) -> None:
    async with httpx.AsyncClient(
        base_url=wrapper_url.rstrip("/"), headers={"X-Integration-Key": key}, timeout=10
    ) as http:
        while True:
            report = await asyncio.to_thread(sampler.sample)
            if report is not None:
                try:
                    (await http.post("/metrics/samples", json=report)).raise_for_status()
                except httpx.HTTPError as err:
                    log.warning("report not delivered: %s", err)
            await asyncio.sleep(interval_s)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        description="Report the lab host's CPU and memory to the wrapper."
    )
    parser.add_argument("--worktrees", default=str(Path.home() / ".lab" / "worktrees"))
    parser.add_argument("--cgroup-root", default="/sys/fs/cgroup")
    parser.add_argument("--claude-logs", default=str(Path.home() / ".claude" / "projects"))
    parser.add_argument("--interval", type=float, default=INTERVAL_S)
    args = parser.parse_args(argv)
    url, key = os.environ.get("SFCT_WRAPPER_URL", ""), os.environ.get("SFCT_INTEGRATION_KEY", "")
    if not url or not key:
        raise SystemExit("SFCT_WRAPPER_URL and SFCT_INTEGRATION_KEY must be set")
    logging.basicConfig(level=logging.INFO)
    sampler = Sampler(
        worktrees=args.worktrees, cgroup_root=args.cgroup_root, claude_logs=args.claude_logs
    )
    asyncio.run(run(url, key, sampler, args.interval))


if __name__ == "__main__":
    main()
