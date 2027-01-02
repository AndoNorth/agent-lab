"""Monthly snapshots: metrics design story 9 (issue #197), docs/system-design/metrics.md.

The records are the seeded mock-stack runs of test_metrics.py, all recorded on 31 December 2026, so the snapshot of
2026-12 is written by a clock set on 1 January 2027.
"""

import json
from datetime import UTC, datetime

import pytest

from tests.ticket_agent.test_metrics import SEEDED, events, record
from ticket_agent import snapshots
from ticket_agent.metrics import MetricsStore

FIRST_OF_JANUARY = datetime(2027, 1, 1, 2, tzinfo=UTC).timestamp()


def seeded(clock: float = FIRST_OF_JANUARY, **later) -> MetricsStore:
    store = MetricsStore(clock=lambda: clock)
    for run_id in SEEDED:
        store.index(
            run_id,
            {**record(run_id), **later.get(run_id, {})},
            events(run_id) if "run-6" in run_id else [],
        )
    return store


def test_the_first_of_the_month_writes_the_month_just_ended_as_json_and_a_report(tmp_path):
    store = seeded()

    assert snapshots.write_due(store, tmp_path) is None

    snap = json.loads((tmp_path / "metrics-snapshot-2026-12.json").read_text())
    report = (tmp_path / "metrics-snapshot-2026-12.md").read_text()
    assert snap["month"] == "2026-12"
    assert snap["flow"]["runs"]["value"] == 4
    # Run-6 and run-16 completed with no send-back, as test_metrics.py reads the same records.
    assert snap["flow"]["first_pass_success"]["value"] == 0.5
    assert snap["flow"]["send_backs_per_run"]["value"] == 0.5
    assert (
        snap["cost"]["cost_per_merged_pr"]["merged_prs"] == 3
    )  # run-1 completed after its send-backs; run-15 was cancelled
    assert snap["cost"]["cost_per_merged_pr"]["unit"] == "usd"
    assert "fixture" in snap["projects"]
    assert report.startswith("# Metrics for 2026-12\n")
    assert "## Top failure reasons by step" in report
    assert "## Loops and tools: fixture" in report


def test_a_snapshot_holds_only_the_month_it_names(tmp_path):
    december = datetime(2026, 12, 15, tzinfo=UTC).isoformat()
    november = datetime(2026, 11, 15, tzinfo=UTC).isoformat()
    store = seeded(
        **{"run-1-4cb56394": {"recorded_at": november}, "run-6-e5a58b29": {"recorded_at": december}}
    )

    snapshots.write_due(store, tmp_path)

    # Run-1 was recorded in November, so December holds the other three runs.
    assert (
        json.loads((tmp_path / "metrics-snapshot-2026-12.json").read_text())["flow"]["runs"][
            "value"
        ]
        == 3
    )


def test_a_missing_snapshot_holds_back_the_first_day_of_a_31_day_month_from_the_prune(
    tmp_path, monkeypatch
):
    """Without the hold, 30 days before 1 January 02:00 is 2 December, which deletes the 1 December run unread."""
    first = datetime(2026, 12, 1, 1, tzinfo=UTC).isoformat()
    store = seeded(**{"run-1-4cb56394": {"recorded_at": first}})
    monkeypatch.setattr(
        snapshots, "build", lambda *_: (_ for _ in ()).throw(RuntimeError("disk full"))
    )

    keep_from = snapshots.write_due(store, tmp_path)
    deleted = store.prune(30, keep_from)

    assert keep_from == datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    assert deleted["runs"] == 0
    assert not (tmp_path / "metrics-snapshot-2026-12.json").exists()


def test_the_prune_after_a_written_snapshot_has_already_read_the_first_day(tmp_path):
    first = datetime(2026, 12, 1, 1, tzinfo=UTC).isoformat()
    store = seeded(**{"run-1-4cb56394": {"recorded_at": first}})

    keep_from = snapshots.write_due(store, tmp_path)
    deleted = store.prune(30, keep_from)

    assert keep_from is None
    assert deleted["runs"] == 1
    assert (
        json.loads((tmp_path / "metrics-snapshot-2026-12.json").read_text())["flow"]["runs"][
            "value"
        ]
        == 4
    )


def test_no_snapshot_is_written_twice_or_for_a_month_with_no_runs(tmp_path):
    snapshots.write_due(seeded(), tmp_path)
    written = (tmp_path / "metrics-snapshot-2026-12.json").stat().st_mtime_ns

    snapshots.write_due(seeded(), tmp_path)
    empty = tmp_path / "empty"
    snapshots.write_due(MetricsStore(clock=lambda: FIRST_OF_JANUARY), empty)

    assert (tmp_path / "metrics-snapshot-2026-12.json").stat().st_mtime_ns == written
    assert not empty.exists()


def test_latest_is_the_newest_month_with_its_report(tmp_path):
    assert snapshots.latest(tmp_path) is None
    for month in ("2026-11", "2026-12"):
        (tmp_path / f"metrics-snapshot-{month}.json").write_text(json.dumps({"month": month}))
        (tmp_path / f"metrics-snapshot-{month}.md").write_text(f"# {month}\n")

    found = snapshots.latest(tmp_path)

    assert found == {"month": "2026-12", "report": "# 2026-12\n", "snapshot": {"month": "2026-12"}}


@pytest.mark.parametrize(("month", "end"), [("2026-12", "2027-01-01"), ("2027-01", "2027-02-01")])
def test_a_month_ends_where_the_next_begins(month, end):
    assert (
        snapshots.month_bounds(month)[1]
        == datetime.fromisoformat(end).replace(tzinfo=UTC).timestamp()
    )


def test_cost_per_merged_pr_on_the_cost_route_is_the_snapshots_for_the_same_runs(tmp_path):
    """Issue #215: the page and the monthly snapshot must agree, so the route serves the snapshot's rule."""
    # Run-15 was cancelled, and its dear cost must stay out of the mean of the three runs that merged.
    store = seeded(
        **{
            "run-1-4cb56394": {"cost_usd": 0.30},
            "run-6-e5a58b29": {"cost_usd": 0.60},
            "run-16-66d5cabf": {"cost_usd": 0.90},
            "run-15-2eaf59d7": {"cost_usd": 5.0},
        }
    )

    snapshots.write_due(store, tmp_path)

    snap = json.loads((tmp_path / "metrics-snapshot-2026-12.json").read_text())
    served = store.cost("90d")["cost_per_merged_pr"]
    assert served == snap["cost"]["cost_per_merged_pr"]
    assert served["value"] == 0.6
    assert served["merged_prs"] == 3
    assert served["partial"] is False


def test_cost_per_merged_pr_with_no_merged_run_is_null_not_zero():
    store = seeded(**{r: {"outcome": "CANCELLED"} for r in SEEDED})

    served = store.cost("90d")["cost_per_merged_pr"]

    assert served["value"] is None
    assert served["partial"] is False
    assert served["merged_prs"] == 0
