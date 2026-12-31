"""The metrics database: metrics design stories 2 and 6 (issues #190 and #194), docs/system-design/metrics.md.

The records in `runs/` are real `run.json` files of seeded runs on the mock stack (scripts/seed-runs.sh): run-1 with a
plan send-back and a merge request send-back, run-6 clean with a guard block and an allow-list refusal in its
implement job, run-15 cancelled at the plan gate, and run-16 with a round of answered questions.
"""

import json
from datetime import datetime
from pathlib import Path

import pytest

from agent_runner.harness.fake import GUARD_MESSAGE
from n8n_integration.errors import IntegrationError
from n8n_integration.testing import FakeGateway, FakeRunner
from ticket_agent.budget import cost_usd
from ticket_agent.metrics import InvalidQuery, MetricsStore, error_kind, index_run, rebuild

RUNS = Path(__file__).parent / "runs"
SEEDED = ("run-1-4cb56394", "run-6-e5a58b29", "run-15-2eaf59d7", "run-16-66d5cabf")


def record(run_id: str) -> dict:
    return json.loads((RUNS / f"{run_id}.json").read_text())


def events(run_id: str) -> list[dict]:
    return json.loads((RUNS / f"{run_id}.workspace-events.json").read_text())["events"]


def after_last_record(seconds: float) -> float:
    """A clock reading `seconds` after the newest seeded record was written."""
    newest = max(datetime.fromisoformat(record(r)["recorded_at"]) for r in SEEDED)
    return newest.timestamp() + seconds


@pytest.fixture
def store() -> MetricsStore:
    filled = MetricsStore(clock=lambda: after_last_record(60))
    for run_id in SEEDED:
        filled.index(run_id, record(run_id), [])
    return filled


def value(metric: dict):
    return metric["value"]


def test_flow_counts_send_backs_question_rounds_and_first_pass_success(store):
    flow = store.flow("24h", live=[])

    assert value(flow["runs"]) == 4
    # run-1 was sent back at the plan gate and at the merge request gate.
    assert value(flow["send_backs"]["total"]) == 2
    assert value(flow["send_backs"]["per_run"]) == 0.5
    assert value(flow["question_rounds"]["total"]) == 1
    # Of the four ended runs, run-6 and run-16 completed with no send-back and no retry.
    assert flow["first_pass_success"]["value"] == 0.5
    assert flow["first_pass_success"]["ended_runs"] == 4
    assert flow["first_pass_success"]["partial"] is True


def test_step_time_and_gate_waits_are_nearest_rank_percentiles_of_the_rows_durations(store):
    flow = store.flow("24h", live=[])

    plan = next(s for s in flow["step_time"] if s["step"] == "plan")
    # The six plan rows took 491, 252, 531, 847, 512 and 200 ms.
    assert plan["rows"] == 6
    assert (value(plan["p50_ms"]), value(plan["p90_ms"])) == (491, 847)
    assert plan["p50_ms"]["unit"] == "ms" and plan["p50_ms"]["better"] == "down"
    approve = next(g for g in flow["gate_waits"] if g["step"] == "approve_plan")
    # run-15's gate was cancelled while it waited, so it has no duration and is left out.
    assert approve["rows"] == 4
    assert value(approve["total_ms"]) == 943 + 264 + 844 + 435
    assert [g["step"] for g in flow["step_time"]] == [
        "fetch_ticket",
        "plan",
        "implement",
        "open_mr",
        "comment",
    ]


def test_runs_in_flight_are_bucketed_from_the_live_states_and_are_a_gap_when_unread(store):
    live = [
        ("run-2-aaaaaaaa", "RUNNING"),
        ("run-3-aaaaaaaa", "AWAITING_PLAN_APPROVAL"),
        ("run-4-aaaaaaaa", "FAILED"),
        ("run-5-aaaaaaaa", "AWAITING_MR_REVIEW"),
        ("run-6-e5a58b29", "COMPLETED"),
    ]

    counted = store.flow("24h", live=live)["runs_in_flight"]
    unread = store.flow("24h", live=None)["runs_in_flight"]

    assert {k: value(v) for k, v in counted.items()} == {
        "running": 1,
        "waiting_on_you": 2,
        "in_review": 1,
        "unknown": 0,
        "total": 4,
    }
    assert value(unread["total"]) is None and unread["total"]["partial"] is True


def test_a_window_holds_only_the_runs_recorded_inside_it(store):
    two_hours_later = after_last_record(2 * 3600)

    assert value(store.flow("1h", live=[], now=two_hours_later)["runs"]) == 0
    assert value(store.cost("24h", now=two_hours_later)["runs"]) == 4


def test_cost_by_step_carries_the_gateway_ledger_of_each_model_rows_job():
    store = MetricsStore(clock=lambda: after_last_record(60))
    # The gateway's totals for run-1's two plan jobs, which the plan rows' own counts match on the mock stack.
    ledger = {
        "run-1-4cb56394-plan-1": {"input_tokens": 423, "output_tokens": 20, "requests": 1},
        "run-1-4cb56394-plan-2": {"input_tokens": 451, "output_tokens": 35, "requests": 1},
    }
    store.index("run-1-4cb56394", record("run-1-4cb56394"), [], ledger)

    by_step = store.cost("24h", by="step")
    by_run = store.cost("24h", by="run")

    plan = next(s for s in by_step["per_step"] if s["step"] == "plan")
    assert (value(plan["ledger_input_tokens"]), value(plan["ledger_output_tokens"])) == (874, 55)
    implement = next(s for s in by_step["per_step"] if s["step"] == "implement")
    assert value(implement["ledger_input_tokens"]) is None
    assert [
        (r["run_id"], value(r["tokens"]), value(r["ledger_tokens"])) for r in by_run["per_run"]
    ] == [("run-1-4cb56394", 929, 929)]


def test_cost_per_run_is_the_windows_cost_over_its_runs_rounded_to_six_places():
    """The mock model costs nothing, so run-6's plan row is priced here as the same tokens on Sonnet."""
    priced = record("run-6-e5a58b29")
    plan = next(r for r in priced["steps"] if r["step"] == "plan")
    plan["cost_usd"] = priced["cost_usd"] = cost_usd(389, 20, "sonnet")
    store = MetricsStore(clock=lambda: after_last_record(60))
    store.index("run-6-e5a58b29", priced, [])
    for run_id in ("run-1-4cb56394", "run-15-2eaf59d7", "run-16-66d5cabf"):
        store.index(run_id, record(run_id), [])

    cost = store.cost("24h")

    assert value(cost["cost_usd"]) == cost_usd(389, 20, "sonnet")
    # Four runs split the cost into more than six decimal places.
    assert value(cost["cost_per_run"]) == round(cost_usd(389, 20, "sonnet") / 4, 6)
    assert cost["cost_usd"]["unit"] == "usd"


@pytest.mark.parametrize(
    ("window", "by", "error"),
    [("2d", "run", "invalid_window"), ("30d", "ticket", "invalid_by")],
)
def test_a_window_or_grouping_outside_its_set_names_the_allowed_values(store, window, by, error):
    with pytest.raises(InvalidQuery) as raised:
        store.cost(window, by=by)

    assert raised.value.error == error
    assert raised.value.allowed == (
        ["1h", "24h", "7d", "30d", "90d"] if error == "invalid_window" else ["run", "step"]
    )


def test_one_runs_metrics_carry_its_steps_gate_waits_and_ledger_total(store):
    store.index(
        "run-16-66d5cabf",
        record("run-16-66d5cabf"),
        [],
        {"run-16-66d5cabf-plan-2": {"input_tokens": 445, "output_tokens": 53, "requests": 1}},
    )

    run = store.run("run-16-66d5cabf")

    assert run["outcome"] == "COMPLETED" and run["source"] == "run_json"
    assert [(g["step"], g["iteration"], g["duration_ms"]) for g in run["gate_waits"]] == [
        ("answer", 1, 921),
        ("approve_plan", 1, 435),
        ("review_mr", 1, 218),
    ]
    assert [s["job_id"] for s in run["steps"] if s["step"] in ("plan", "implement")] == [
        "run-16-66d5cabf-plan-1",
        "run-16-66d5cabf-plan-2",
        "run-16-66d5cabf-implement-1",
    ]
    assert {k: value(v) for k, v in run["ledger"].items()} == {
        "input_tokens": 445,
        "output_tokens": 53,
    }
    assert value(run["tokens"]) == 862
    assert run["resource_peak"] is None and run["sampler"] == "offline"
    assert store.run("run-9-aaaaaaaa") is None


def test_workspace_serves_a_seeded_refusals_example_texts_and_counts_it_from_tool_use():
    store = MetricsStore(clock=lambda: after_last_record(60))
    store.index("run-6-e5a58b29", record("run-6-e5a58b29"), events("run-6-e5a58b29"))

    refusals = store.workspace("30d")["refusals"]

    assert [r["rule"] for r in refusals] == ["allow:Bash(npm)", "guard:--no-preserve-root"]
    guard = refusals[1]
    assert [(e["job_id"], e["step"], e["input"], e["message"]) for e in guard["examples"]] == [
        (
            "run-6-e5a58b29-implement-1",
            "implement",
            "rm -rf --no-preserve-root build",
            GUARD_MESSAGE,
        )
    ]
    # The count is the one in the job's tool_use map, not the number of example texts.
    assert guard["count"]["value"] == 1 and guard["count"]["source"] == "tool_use"


@pytest.mark.parametrize(
    ("step", "last_error", "kind"),
    [
        ("implement", "the agent finished without changing any file", "no_changes"),
        ("implement", "the harness did not finish within 900s", "timeout"),
        ("implement", "git could not prepare the workspace: exit 128", "git"),
        ("implement", "the job's token allowance is spent", "budget"),
        ("plan", "Stopped: budget exhausted", "budget"),
        ("implement", "Stopped by the shared inference limit", "rate_limit"),
        ("implement", "agent runner job run-2-aaaaaaaa-implement-1 is lost", "job_lost"),
        ("implement", "the agent asked for input after the question limit", "questions"),
        ("preflight", "node is missing", "preflight"),
        ("approve_plan", "Cancelled", "cancelled"),
        ("open_mr", "the code host answered 500", "other"),
    ],
)
def test_a_failed_rows_error_is_counted_under_its_kind(step, last_error, kind):
    """The runner's and the workflow's own failure texts, each under the kind the failure reasons are grouped by."""
    assert error_kind(step, "failed", last_error) == kind


def test_failure_reasons_group_the_failed_rows_by_step_and_kind_leaving_out_cancels():
    failed = record("run-6-e5a58b29")
    implement = next(r for r in failed["steps"] if r["step"] == "implement")
    implement.update(status="failed", last_error="the agent finished without changing any file")
    failed["outcome"] = "FAILED"
    store = MetricsStore(clock=lambda: after_last_record(60))
    store.index("run-6-e5a58b29", failed, [])
    store.index("run-15-2eaf59d7", record("run-15-2eaf59d7"), [])

    reasons = store.workspace("30d")["failure_reasons"]

    assert [(r["step"], r["kind"], value(r["rows"])) for r in reasons] == [
        ("implement", "no_changes", 1)
    ]


async def test_index_run_reads_the_record_and_events_from_the_runner_with_the_ledger_totals():
    runner = FakeRunner()
    for name, content in (
        ("run.json", record("run-6-e5a58b29")),
        ("workspace-events.json", {"events": events("run-6-e5a58b29")}),
    ):
        await runner.put_artifact("run-6-e5a58b29", name, json.dumps(content), "end", "k")
    gateway = FakeGateway()
    gateway.spend("run-6-e5a58b29-plan-1", 389, 20)
    store = MetricsStore(clock=lambda: after_last_record(60))

    indexed = await index_run(store, runner, gateway, "run-6-e5a58b29")

    assert indexed == {"run_id": "run-6-e5a58b29", "steps": 7, "events": 2}
    plan = next(s for s in store.run("run-6-e5a58b29")["steps"] if s["step"] == "plan")
    assert (plan["ledger_input_tokens"], plan["ledger_output_tokens"]) == (389, 20)


async def test_a_record_holding_only_what_prepare_pinned_is_not_indexed():
    runner = FakeRunner()
    await runner.put_artifact(
        "run-2-aaaaaaaa", "run.json", json.dumps({"base_sha": "0123456789abcdef"}), "prepare", "k"
    )
    store = MetricsStore()

    assert await index_run(store, runner, None, "run-2-aaaaaaaa") is None
    assert not store.known("run-2-aaaaaaaa")


async def test_rebuild_indexes_every_stored_run_and_drops_runs_the_store_no_longer_holds(store):
    runner = FakeRunner()
    for run_id in ("run-6-e5a58b29", "run-16-66d5cabf"):
        await runner.put_artifact(run_id, "run.json", json.dumps(record(run_id)), "end", "k")

    count = await rebuild(store, runner, None)

    assert count == 2
    assert [store.known(r) for r in SEEDED] == [False, True, False, True]


async def test_a_rebuild_that_cannot_list_the_runs_leaves_the_index_as_it_was(store):
    runner = FakeRunner()
    runner.error = IntegrationError(503, "cannot reach the agent runner", True)

    with pytest.raises(IntegrationError):
        await rebuild(store, runner, None)

    assert all(store.known(r) for r in SEEDED)


def test_a_database_file_keeps_its_rows_across_a_restart_and_a_new_one_asks_to_be_filled(tmp_path):
    path = str(tmp_path / "metrics.db")
    first = MetricsStore(path)
    first.index("run-6-e5a58b29", record("run-6-e5a58b29"), [])
    first.close()

    again = MetricsStore(path)

    assert first.fresh is True and again.fresh is False
    assert again.known("run-6-e5a58b29")


def test_the_ledger_check_warns_when_the_ledger_and_the_step_rows_differ_by_more_than_five_percent():
    # Intent: story 5 of docs/system-design/metrics.md, the ledger check on gateway-routed jobs.
    store = MetricsStore(clock=lambda: after_last_record(60))
    ledger = {
        # The plan rows of run-1 hold 423 + 20 and 451 + 35 tokens, so the first matches and the second is 20 over.
        "run-1-4cb56394-plan-1": {"input_tokens": 423, "output_tokens": 20, "requests": 1},
        "run-1-4cb56394-plan-2": {
            "input_tokens": 451,
            "output_tokens": 55,
            "requests": 1,
            "estimated": True,
        },
    }
    store.index("run-1-4cb56394", record("run-1-4cb56394"), [], ledger)

    check = store.cost("24h")["ledger_check"]

    assert value(check["jobs"]) == 2
    assert value(check["ledger_tokens"]) == 949
    assert value(check["step_tokens"]) == 929
    assert value(check["gap"]) == 0.0211
    assert check["warning"] is False and check["estimated"] is True


def test_the_ledger_check_has_no_gap_when_the_gateway_counted_no_job():
    store = MetricsStore(clock=lambda: after_last_record(60))
    store.index("run-1-4cb56394", record("run-1-4cb56394"), [], {})

    check = store.cost("24h")["ledger_check"]

    assert value(check["jobs"]) == 0 and check["warning"] is False
    assert check["gap"]["partial"] is True


def ts_of(run_id: str) -> float:
    return datetime.fromisoformat(record(run_id)["recorded_at"]).timestamp()


def count(store: MetricsStore, table: str) -> int:
    return store.rows(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


def test_prune_deletes_a_run_past_the_retention_with_its_rows_and_keeps_the_rest():
    """Metrics design story 8 (issue #196): rows past SFCT_METRICS_RETENTION_DAYS are deleted."""
    # The window starts between run-1 (recorded first) and run-16 (the next).
    now = ts_of("run-16-66d5cabf") - 1 + 30 * 86_400
    store = MetricsStore(clock=lambda: now)
    for run_id in SEEDED:
        store.index(run_id, record(run_id), events("run-6-e5a58b29") if "run-6" in run_id else [])
    run_1_steps = len(record("run-1-4cb56394")["steps"])
    steps_before = count(store, "steps")

    deleted = store.prune(30)

    assert deleted["runs"] == 1
    assert deleted["steps"] == run_1_steps
    assert count(store, "steps") == steps_before - run_1_steps
    assert [r["run_id"] for r in store.rows("SELECT run_id FROM runs ORDER BY run_id")] == [
        "run-15-2eaf59d7",
        "run-16-66d5cabf",
        "run-6-e5a58b29",
    ]
    # Run-6's tool use and refusal examples survive, run-1 has none left.
    assert count(store, "workspace_events") == len(events("run-6-e5a58b29"))
    assert store.rows("SELECT 1 FROM tool_use WHERE run_id = 'run-1-4cb56394'") == []


def test_prune_leaves_the_newest_build_of_a_project_when_every_run_is_past_the_window():
    older = {**record("run-1-4cb56394")}
    older["workspace"] = {**older["workspace"], "commit": "a" * 40}
    store = MetricsStore(clock=lambda: ts_of("run-6-e5a58b29") + 60 * 86_400)
    store.index("run-1-4cb56394", older, [])
    store.index("run-6-e5a58b29", record("run-6-e5a58b29"), [])
    assert count(store, "workspace_builds") == 2

    deleted = store.prune(30)

    assert deleted["runs"] == 2
    kept = store.rows("SELECT build FROM workspace_builds")
    # Both runs are gone, so no run names a build, and only the later one of the layer stays.
    assert [r["build"] for r in kept] == ["fixture@10f8e009a06e"]


def test_prune_keeps_host_samples_for_the_smaller_of_the_setting_and_fourteen_days():
    now = 1_000_000_000.0
    store = MetricsStore(clock=lambda: now)
    db = store._db
    for age_days in (1, 13, 15, 29, 31):
        ts = now - age_days * 86_400
        db.execute("INSERT INTO samples VALUES (?, 'host', NULL, 'scope', 1.0, 1, 1, NULL)", (ts,))
        db.execute(
            "INSERT INTO rollups VALUES (?, 'host', NULL, 'scope', 1, 1.0, 1.0, 1.0, 1)",
            (int(ts // 3600 * 3600),),
        )
    db.commit()

    store.prune(30)

    assert count(store, "samples") == 2
    # Hourly rollups follow the setting itself, so the 15- and 29-day ones stay.
    assert count(store, "rollups") == 4
