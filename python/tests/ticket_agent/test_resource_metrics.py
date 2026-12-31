"""Host resource metrics: metrics design story 4 (issue #192), docs/system-design/metrics.md, "1. Resources".

Reports are shaped as the sampler posts them, with numbers worked out by hand. The run record is the real
`run.json` of a seeded mock-stack run, with its plan step's model changed to a Claude model.
"""

import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from ticket_agent.metrics import InvalidQuery, MetricsStore
from ticket_agent.resource_metrics import Report, ingest, resources

RUN = "run-6-e5a58b29"
T0 = 1_798_714_800.0  # 2026-12-31T11:00:00Z
GIB = 1024**3


def scope_point(run_id: str, cpu: float, mem: int, method: str = "scope") -> dict:
    name = f"sfct-{run_id}-plan-1-9f3e.scope" if method == "scope" else f"workdir:{run_id}"
    return {"scope": name, "run_id": run_id, "method": method, "cpu_pct": cpu, "mem_bytes": mem}


def report(at: float, host_cpu: float, host_mem: int, scopes: list[dict], claude=None) -> Report:
    return Report.model_validate(
        {
            "at": at,
            "host": {
                "method": "proc",
                "cpu_pct": host_cpu,
                "mem_bytes": host_mem,
                "mem_total_bytes": 16 * GIB,
            },
            "scopes": scopes,
            **({"claude": claude} if claude else {}),
        }
    )


@pytest.fixture
def store() -> MetricsStore:
    return MetricsStore(clock=lambda: T0 + 40)


def fill(store: MetricsStore) -> None:
    ingest(
        store,
        report(
            T0, 20.0, 4 * GIB, [scope_point(RUN, 5.0, 1 * GIB)], {"buckets": [], "partial": False}
        ),
    )
    ingest(
        store,
        report(
            T0 + 15,
            40.0,
            6 * GIB,
            [
                scope_point(RUN, 10.0, 2 * GIB),
                scope_point("run-7-aaaaaaaa", 10.0, 1 * GIB, "workdir"),
            ],
            {"buckets": [], "partial": False},
        ),
    )


def test_a_sampled_runs_scope_appears_under_its_run_id_with_its_sampling_method(store):
    fill(store)

    answer = resources(store, "1h", "run")

    assert answer["sampler"] == "online"
    assert [(r["run_id"], r["peak"]) for r in answer["runs"]] == [
        (RUN, {"cpu_pct": 10.0, "mem_bytes": 2 * GIB}),
        ("run-7-aaaaaaaa", {"cpu_pct": 10.0, "mem_bytes": 1 * GIB}),
    ]
    assert [s["methods"] for s in answer["runs"][1]["series"]] == [["workdir"]]
    assert [p["method"] for p in answer["host"]["series"]] == ["proc", "proc"]
    assert [p["methods"] for p in answer["factory"]["series"]] == [["scope"], ["scope", "workdir"]]


def test_the_factorys_share_is_its_scopes_over_the_hosts_use_and_stays_between_0_and_1(store):
    fill(store)

    factory = resources(store, "1h")["factory"]

    # CPU: (5 + 10 + 10) over (20 + 40). Memory: (1 + 2 + 1) GiB over (4 + 6) GiB.
    assert factory["cpu_share"]["value"] == round(25 / 60, 4)
    assert factory["memory_share"]["value"] == round(4 / 10, 4)
    assert factory["cpu_share"]["unit"] == "share"


def test_a_scope_busier_than_the_host_reading_is_capped_at_a_share_of_1(store):
    ingest(store, report(T0, 5.0, 1 * GIB, [scope_point(RUN, 9.0, 2 * GIB)]))

    factory = resources(store, "1h")["factory"]

    assert (factory["cpu_share"]["value"], factory["memory_share"]["value"]) == (1.0, 1.0)


def test_a_host_that_has_not_reported_recently_is_offline_and_one_that_never_did_has_no_values():
    never = MetricsStore(clock=lambda: T0)
    assert resources(never, "1h")["sampler"] == "offline"
    assert resources(never, "1h")["host"]["cpu"]["value"] is None
    assert resources(never, "1h")["host"]["cpu"]["partial"] is True

    stale = MetricsStore(clock=lambda: T0 + 61)
    ingest(stale, report(T0, 20.0, 4 * GIB, []))
    assert resources(stale, "1h")["sampler"] == "offline"
    assert resources(stale, "1h")["last_report_at"] == "2026-12-31T11:00:00+00:00"


def indexed_claude_run(store: MetricsStore) -> None:
    record = json.loads((Path(__file__).parent / "runs" / f"{RUN}.json").read_text())
    record = copy.deepcopy(record)
    for row in record["steps"]:
        if row["step"] == "plan":
            row["tokens"] = 300
            row["detail"]["model"] = "claude-sonnet-5-5"
    # The seeded run's local model row stays: only Claude rows count toward the share.
    record["steps"].append(
        {
            **record["steps"][1],
            "step": "implement",
            "tokens": 5000,
            "detail": {"model": "qwen3:8b"},
            "iteration": 1,
        }
    )
    record["recorded_at"] = "2026-12-31T10:59:00+00:00"
    store.index(RUN, record, [])


def test_the_claude_share_counts_claude_step_rows_against_the_other_tokens_the_sampler_read(store):
    indexed_claude_run(store)
    ingest(
        store,
        report(
            T0,
            20.0,
            4 * GIB,
            [],
            {"buckets": [{"hour_ts": int(T0), "tokens": 700}], "partial": False},
        ),
    )

    share = resources(store, "1h")["claude_share"]

    assert (share["factory_tokens"], share["other_tokens"]) == (300, 700)
    assert share["value"] == 0.3
    assert share["partial"] is False


def test_an_unreadable_claude_log_marks_the_share_partial_and_a_missing_reading_does_too(store):
    indexed_claude_run(store)
    ingest(store, report(T0, 20.0, 4 * GIB, [], {"buckets": [], "partial": True}))
    assert resources(store, "1h")["claude_share"]["partial"] is True

    unread = MetricsStore(clock=lambda: T0 + 40)
    ingest(unread, report(T0, 20.0, 4 * GIB, []))
    assert resources(unread, "1h")["claude_share"]["partial"] is True


def test_a_window_over_a_day_reads_the_hourly_rollup_folded_from_the_samples(store):
    fill(store)

    answer = resources(store, "7d", "run")

    [host] = answer["host"]["series"]
    # The hour holds two host samples at 20 and 40 percent.
    assert host["cpu_pct"] == 30.0
    run = next(r for r in answer["runs"] if r["run_id"] == RUN)
    assert (run["series"][0]["cpu_pct"], run["peak"]["cpu_pct"]) == (7.5, 10.0)


def test_samples_survive_a_schema_change_that_drops_the_run_tables(tmp_path):
    path = str(tmp_path / "metrics.db")
    first = MetricsStore(path, clock=lambda: T0 + 40)
    fill(first)
    first.write([("UPDATE meta SET value = '0' WHERE key = 'schema'", ())])
    first.close()

    reopened = MetricsStore(path, clock=lambda: T0 + 40)

    assert reopened.fresh is True
    assert len(resources(reopened, "1h")["host"]["series"]) == 2


def test_an_unknown_by_is_refused_with_the_allowed_values(store):
    with pytest.raises(InvalidQuery) as err:
        resources(store, "1h", "pod")

    assert (err.value.error, err.value.allowed) == ("invalid_by", ["host", "run"])


def test_a_report_with_an_impossible_cpu_percent_is_refused():
    with pytest.raises(ValidationError):
        report(T0, 140.0, 1 * GIB, [])
