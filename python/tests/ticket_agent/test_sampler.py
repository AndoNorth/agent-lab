"""The host sampler: metrics design story 4 (issue #192), docs/system-design/metrics.md, "The dispatch pattern" and
"1. Resources".

The fake /proc and cgroup trees hold the files' real formats (`/proc/stat`, `/proc/meminfo`, cgroup v2's `cpu.stat` and
`memory.current`), with counters worked out by hand. The working-folder fallback runs against the real /proc.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ticket_agent.sampler import ClaudeLogs, Sampler, run_id_of_folder, run_id_of_scope

RUN = "run-SWF-12-1a2b3c4d"
SCOPE = f"sfct-{RUN}-implement-2-9f3e.scope"


def test_a_scope_name_parses_back_to_its_run_id_whatever_the_ticket_id_holds():
    assert run_id_of_scope(SCOPE) == RUN
    assert run_id_of_scope("sfct-run-7-aaaaaaaa-plan-1-0000.scope") == "run-7-aaaaaaaa"
    assert run_id_of_scope("session-3.scope") is None
    assert run_id_of_scope(f"sfct-{RUN}-implement-2.scope") is None


def test_a_working_folder_names_its_run_by_its_first_folder_under_the_worktrees():
    root = "/home/lab/.lab/worktrees"

    assert run_id_of_folder(f"{root}/{RUN}/implement-2-9f3e/work", root) == RUN
    assert run_id_of_folder("/home/lab/code", root) is None
    assert run_id_of_folder(f"{root}/stray", root) is None


def fake_proc(root: Path, busy: int, idle: int, available_kib: int) -> Path:
    proc = root / "proc"
    proc.mkdir(exist_ok=True)
    (proc / "stat").write_text(f"cpu  {busy} 0 0 {idle} 0 0 0 0 0 0\ncpu0 1 0 0 1 0 0 0 0 0 0\n")
    (proc / "meminfo").write_text(
        f"MemTotal:       16000000 kB\nMemFree:         100000 kB\nMemAvailable:   {available_kib} kB\n"
    )
    return proc


def fake_scope(root: Path, cpu_us: int, mem: int) -> None:
    scope = root / "user.slice" / "user-1000.slice" / SCOPE
    scope.mkdir(parents=True, exist_ok=True)
    (scope / "cpu.stat").write_text(f"usage_usec {cpu_us}\nuser_usec 1\nsystem_usec 1\n")
    (scope / "memory.current").write_text(f"{mem}\n")


def test_a_report_gives_host_cpu_and_memory_and_each_scope_under_its_run_id(tmp_path, monkeypatch):
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    cgroups = tmp_path / "cgroup"
    clock = iter([1000.0, 1015.0])
    sampler = Sampler(
        worktrees=str(tmp_path / "worktrees"),
        cgroup_root=str(cgroups),
        proc=str(fake_proc(tmp_path, 400, 600, 8_000_000)),
        clock=lambda: next(clock),
    )
    fake_scope(cgroups, 2_000_000, 500_000_000)
    assert sampler.sample() is None

    # 15 seconds later: the host did 300 busy and 700 idle jiffies, so 30 percent. The scope used 6 CPU seconds of
    # the 15 * 4 = 60 available, so 10 percent of the computer.
    fake_proc(tmp_path, 700, 1300, 4_000_000)
    fake_scope(cgroups, 8_000_000, 900_000_000)
    report = sampler.sample()

    assert report["host"] == {
        "method": "proc",
        "cpu_pct": 30.0,
        "mem_bytes": 12_000_000 * 1024,
        "mem_total_bytes": 16_000_000 * 1024,
    }
    assert report["scopes"] == [
        {
            "scope": SCOPE,
            "run_id": RUN,
            "method": "scope",
            "cpu_pct": 10.0,
            "mem_bytes": 900_000_000,
        }
    ]


def test_a_process_working_in_a_run_folder_is_sampled_by_working_folder_when_no_scope_exists(
    tmp_path,
):
    folder = tmp_path / "worktrees" / RUN / "implement-1-abcd"
    folder.mkdir(parents=True)
    child = subprocess.Popen(
        [sys.executable, "-c", "import time\nwhile True: time.sleep(0.05)"], cwd=folder
    )
    try:
        sampler = Sampler(
            worktrees=str(tmp_path / "worktrees"), cgroup_root=str(tmp_path / "no-cgroups")
        )
        sampler.sample()
        deadline = time.time() + 5
        report = None
        while time.time() < deadline and not (report and report["scopes"]):
            time.sleep(0.3)
            report = sampler.sample()
    finally:
        child.kill()
        child.wait()

    [point] = report["scopes"]
    assert (point["run_id"], point["method"], point["scope"]) == (RUN, "workdir", f"workdir:{RUN}")
    assert point["mem_bytes"] > 0


def line(kind: str, usage: dict | None, cwd: str, at: str, message_id: str) -> str:
    message = {"id": message_id, **({"usage": usage} if usage else {})}
    return json.dumps(
        {
            "type": kind,
            "cwd": cwd,
            "timestamp": at,
            "requestId": f"req_{message_id}",
            "message": message,
        }
    )


def test_the_claude_logs_give_token_counts_by_hour_and_leave_out_the_factorys_own_sessions(
    tmp_path,
):
    worktrees = str(tmp_path / "worktrees")
    logs = tmp_path / "projects" / "-home-ando-dotfiles"
    logs.mkdir(parents=True)
    own = f"{worktrees}/{RUN}/plan-1-abcd"
    # The same message is written once per streamed chunk, so m1 appears twice and counts once.
    (logs / "a.jsonl").write_text(
        "\n".join(
            [
                line(
                    "assistant",
                    {"input_tokens": 10, "output_tokens": 150},
                    "/home/ando/x",
                    "2026-12-31T10:05:00Z",
                    "m1",
                ),
                line(
                    "assistant",
                    {"input_tokens": 10, "output_tokens": 150},
                    "/home/ando/x",
                    "2026-12-31T10:05:01Z",
                    "m1",
                ),
                line(
                    "assistant",
                    {"input_tokens": 5, "output_tokens": 45},
                    "/home/ando/x",
                    "2026-12-31T11:30:00Z",
                    "m2",
                ),
                line(
                    "assistant",
                    {"input_tokens": 999, "output_tokens": 999},
                    own,
                    "2026-12-31T11:31:00Z",
                    "m3",
                ),
                line("user", None, "/home/ando/x", "2026-12-31T11:32:00Z", "m4"),
            ]
        )
        + "\n"
    )
    now = 1_798_717_200.0  # 2026-12-31T11:40:00Z

    claude = ClaudeLogs(str(tmp_path / "projects"), worktrees)
    first = claude.scan(now)

    assert first == {
        "buckets": [
            {"hour_ts": 1_798_711_200, "tokens": 160},
            {"hour_ts": 1_798_714_800, "tokens": 50},
        ],
        "partial": False,
    }
    # A scan reports only what was written since the last, so a token is never counted twice.
    with (logs / "a.jsonl").open("a") as fh:
        fh.write(
            line(
                "assistant",
                {"input_tokens": 1, "output_tokens": 19},
                "/home/ando/x",
                "2026-12-31T11:39:00Z",
                "m5",
            )
            + "\n"
        )
    assert claude.scan(now + 15) == {
        "buckets": [{"hour_ts": 1_798_714_800, "tokens": 20}],
        "partial": False,
    }


def test_a_log_line_that_holds_usage_but_cannot_be_read_marks_the_count_partial(tmp_path):
    logs = tmp_path / "projects" / "p"
    logs.mkdir(parents=True)
    (logs / "a.jsonl").write_text('{"type": "assistant", "message": {"usage": {broken\n')

    answer = ClaudeLogs(str(tmp_path / "projects"), str(tmp_path / "worktrees")).scan(
        1_798_717_200.0
    )

    assert answer == {"buckets": [], "partial": True}


def test_a_host_without_claude_logs_marks_the_count_partial(tmp_path):
    answer = ClaudeLogs(str(tmp_path / "missing"), str(tmp_path / "worktrees")).scan(
        1_798_717_200.0
    )

    assert answer == {"buckets": [], "partial": True}
