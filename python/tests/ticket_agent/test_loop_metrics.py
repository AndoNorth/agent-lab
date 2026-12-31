"""Loops and tools per project workspace: metrics design story 13 (issue #227), docs/system-design/metrics.md.

Records are the real `run.json` files of seeded mock-stack runs in `runs/`: run-1 with a plan send-back and a merge
request send-back, run-6 clean with a guard block and an allow-list refusal, run-15 cancelled at the plan gate before
any session, and run-16 with a round of answered questions. The builds and the repeated refusal are those records
indexed again under other run ids, commits and counts.
"""

import copy
import json
from datetime import datetime
from pathlib import Path

import pytest

from ticket_agent import loop_metrics, workflows
from ticket_agent.loop_kinds import CEILINGS, classify_rows
from ticket_agent.metrics import GROUPS, InvalidQuery, MetricsStore

RUNS = Path(__file__).parent / "runs"
SEEDED = ("run-1-4cb56394", "run-6-e5a58b29", "run-15-2eaf59d7", "run-16-66d5cabf")


def record(run_id: str) -> dict:
    return json.loads((RUNS / f"{run_id}.json").read_text())


def clock() -> float:
    newest = max(datetime.fromisoformat(record(r)["recorded_at"]) for r in SEEDED)
    return newest.timestamp() + 60


@pytest.fixture
def store() -> MetricsStore:
    filled = MetricsStore(clock=clock)
    for run_id in SEEDED:
        filled.index(run_id, record(run_id), [])
    return filled


def kinds(answer: dict) -> dict[str, dict]:
    return {k["kind"]: k for k in answer["kinds"]}


def test_a_rerun_is_named_by_the_row_before_it():
    steps = record("run-1-4cb56394")["steps"]

    named = [
        (r["step"], r["iteration"], k)
        for r, k in zip(steps, classify_rows(steps), strict=True)
        if k
    ]

    assert named == [("plan", 2, "plan_send_back"), ("implement", 2, "mr_send_back")]
    assert [k for k in classify_rows(record("run-16-66d5cabf")["steps"]) if k] == ["question_round"]


@pytest.mark.parametrize(
    ("before", "last_error", "kind"),
    [
        ("watch_ci", None, "ci_fix"),
        ("approve_investigation", None, "investigation_rework"),
        ("approve_spec", None, "spec_revision"),
        ("answer_decisions", None, "decision_round"),
    ],
)
def test_a_working_step_run_again_after_a_gate_or_a_ci_watch_starts_that_kind(
    before, last_error, kind
):
    step = "shape" if kind in ("spec_revision", "decision_round") else "implement"
    rows = [
        {"step": step, "iteration": 1, "status": "done"},
        {"step": before, "iteration": 1, "status": "done"},
        {"step": step, "iteration": 2, "status": "done"},
    ]

    assert classify_rows(rows) == [None, None, kind]


@pytest.mark.parametrize(
    ("last_error", "kind"),
    [
        ("Stopped: budget exhausted", "budget_stop"),
        ("Stopped by the shared inference limit", "budget_stop"),
        ("the harness did not finish within 900s", "restart"),
    ],
)
def test_a_step_run_again_after_its_own_failed_row_is_a_stop_or_a_restart(last_error, kind):
    rows = [
        {"step": "implement", "iteration": 1, "status": "failed", "last_error": last_error},
        {"step": "implement", "iteration": 2, "status": "done", "last_error": None},
    ]

    assert classify_rows(rows) == [None, kind]


def test_the_ceilings_are_the_workflows_constants():
    assert CEILINGS == {
        "investigation_rework": workflows.MAX_INVESTIGATION_REWORKS,
        "spec_revision": workflows.MAX_SPEC_REVISIONS,
        "question_round": workflows.MAX_QUESTION_ROUNDS,
        "decision_round": workflows.MAX_DECISION_ROUNDS,
    }


def test_loops_count_each_kind_per_ended_run_with_the_time_and_cost_they_add(store):
    answer = loop_metrics.loops(store, "24h", "fixture")
    found = kinds(answer)

    assert answer["ended_runs"]["value"] == 3
    for kind, added_ms in (
        ("plan_send_back", 252 + 943),
        ("mr_send_back", 3163 + 126),
        ("question_round", 200 + 921),
    ):
        assert found[kind]["loops"]["value"] == 1
        assert found[kind]["loops_per_run"]["value"] == round(1 / 3, 4)
        assert found[kind]["share_of_runs"]["value"] == round(1 / 3, 4)
        # The rerun row's time plus the gate or answer row's wait before it.
        assert found[kind]["time_added_ms"]["value"] == added_ms
    assert found["ci_fix"]["loops"]["value"] == 0
    cause = found["plan_send_back"]["causes"]["latest"][0]
    assert cause["text"] == record("run-1-4cb56394")["steps"][3]["feedback"]


def test_the_send_back_rate_of_a_gate_is_its_rows_followed_by_a_rerun(store):
    rates = {
        g["gate"]: g for g in loop_metrics.loops(store, "24h", "fixture")["send_back_rate_per_gate"]
    }

    # run-1, run-6 and run-16 hold four approve_plan rows and four review_mr rows, and run-1 sent each back once.
    assert (
        rates["approve_plan"]["rows"] == 4
        and rates["approve_plan"]["send_back_rate"]["value"] == 0.25
    )
    assert rates["review_mr"]["rows"] == 4 and rates["review_mr"]["send_back_rate"]["value"] == 0.25
    assert "approve_spec" not in rates


def test_lead_time_names_the_step_that_takes_the_most_time_per_ticket(store):
    lead = loop_metrics.loops(store, "24h", "fixture")["lead_time_per_ticket"]

    assert lead["largest"] == "implement"
    assert {s["step"] for s in lead["steps"]} >= {"plan", "implement", "approve_plan"}


def test_a_run_with_no_workspace_is_project_none_and_makes_the_total_partial(store):
    every = loop_metrics.loops(store, "24h", None)
    none = loop_metrics.loops(store, "24h", "none")

    assert every["ended_runs"]["value"] == 4 and every["ended_runs"]["partial"] is True
    assert none["ended_runs"]["value"] == 1
    assert loop_metrics.known_projects(store) == ["fixture", "none"]


def test_an_unknown_project_lists_the_known_ones_and_a_bad_name_is_refused(store):
    with pytest.raises(loop_metrics.UnknownProject) as err:
        loop_metrics.loops(store, "24h", "nope")
    with pytest.raises(InvalidQuery):
        loop_metrics.loops(store, "24h", "No Such/Project")

    assert err.value.known == ["fixture", "none"]


def _other_build(run_id: str, source: str, build: str) -> dict:
    other = copy.deepcopy(record(source))
    other["run_id"] = run_id
    other["workspace"]["commit"] = build * 40
    return other


def test_by_build_compares_builds_and_answers_too_few_for_a_side_under_eight_ended_runs():
    store = MetricsStore(clock=clock)
    for n in range(9):
        store.index(f"run-a{n}", _other_build(f"run-a{n}", "run-6-e5a58b29", "a"), [])
    for n in range(3):
        store.index(f"run-b{n}", _other_build(f"run-b{n}", "run-1-4cb56394", "b"), [])

    answer = loop_metrics.loops(store, "24h", "fixture", by="build")

    sides = {g["key"]: g for g in answer["groups"]}
    assert set(sides) == {"fixture@" + "a" * 12, "fixture@" + "b" * 12}
    assert sides["fixture@" + "a" * 12]["too_few"] is False
    assert sides["fixture@" + "b" * 12]["too_few"] is True
    # Each side still answers its loops by kind, and the three runs of the new build hold three plan send-backs.
    assert kinds(sides["fixture@" + "b" * 12])["plan_send_back"]["loops"]["value"] == 3
    assert answer["comparison"]["too_few"] is True and answer["comparison"]["difference"] is None
    assert [b["build"] for b in answer["builds"]] == sorted(sides)


def test_two_sides_of_eight_runs_each_answer_a_difference_in_numbers_and_no_verdict():
    store = MetricsStore(clock=clock)
    for n in range(8):
        store.index(f"run-a{n}", _other_build(f"run-a{n}", "run-6-e5a58b29", "a"), [])
        store.index(f"run-b{n}", _other_build(f"run-b{n}", "run-1-4cb56394", "b"), [])

    comparison = loop_metrics.loops(store, "24h", "fixture", by="build")["comparison"]

    assert comparison["too_few"] is False
    assert comparison["difference"]["plan_send_back"]["value"] == 1.0
    assert "verdict" not in comparison


def test_a_refusal_rule_is_flagged_at_three_in_one_run_and_not_at_two(store):
    repeated = copy.deepcopy(record("run-6-e5a58b29"))
    repeated["run_id"] = "run-6-repeat"
    repeated["steps"][3]["tool_use"]["refused"]["guard:--no-preserve-root"] = 3
    store.index("run-6-repeat", repeated, [])

    rules = {r["rule"]: r for r in loop_metrics.tools(store, "24h", "fixture")["refusals"]}

    assert rules["guard:--no-preserve-root"]["count"]["value"] == 1 + 3
    assert rules["guard:--no-preserve-root"]["flag"] == {
        "flagged": True,
        "reason": "3 or more in one run",
    }
    assert rules["allow:Bash(npm)"]["flag"]["flagged"] is False
    assert rules["allow:Bash(npm)"]["count"]["value"] == 2


def test_a_rule_over_ten_refusals_in_fourteen_days_is_flagged():
    store = MetricsStore(clock=clock)
    for n in range(11):
        store.index(f"run-6-{n}", {**record("run-6-e5a58b29"), "run_id": f"run-6-{n}"}, [])

    rules = {r["rule"]: r for r in loop_metrics.tools(store, "30d", "fixture")["refusals"]}

    assert rules["allow:Bash(npm)"]["flag"] == {
        "flagged": True,
        "reason": "more than 10 in 14 days",
    }


def test_tools_count_calls_and_errors_by_tool_and_name_agent_use_and_unused_inventory(store):
    answer = loop_metrics.tools(store, "24h", "fixture")

    calls = {t["tool"]: t for t in answer["calls_by_tool"]}
    assert calls["write_file"]["calls"]["value"] == 4
    assert calls["Bash"]["calls"]["value"] == 2 and calls["Bash"]["errors"]["value"] == 2
    worker = next(a for a in answer["named_agent_use"] if a["agent"] == "worker")
    assert worker["loops"]["value"] == 3
    inventory = answer["inventory_against_use"][0]
    by_name = {(t["kind"], t["name"]): t for t in inventory["tools"]}
    assert by_name[("agent", "worker")]["used"] is True
    assert by_name[("agent", "observer")]["unused"] is True
    assert answer["skill_calls"] == []


def test_projects_list_each_project_with_its_newest_build(store):
    answer = loop_metrics.projects(store, "24h")

    by_project = {p["project"]: p for p in answer["projects"]}
    assert set(by_project) == {"fixture", "none"}
    assert by_project["fixture"]["newest_build"] == "fixture@10f8e009a06e"
    assert by_project["fixture"]["loops_per_run"]["value"] == 1.0


def test_workspace_refusals_are_counted_from_tool_use(store):
    refusals = {r["rule"]: r for r in store.workspace("30d")["refusals"]}

    assert refusals["guard:--no-preserve-root"]["count"]["value"] == 1


def walk(node, path="$"):
    if isinstance(node, dict):
        if "value" in node:
            yield path, node
        for k, v in node.items():
            yield from walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from walk(v, f"{path}[{i}]")


def test_every_metric_value_of_every_endpoint_carries_its_unit_and_which_way_is_better(store):
    answers = [
        store.summary("24h", live=[]),
        store.flow("24h", live=[]),
        store.cost("24h", "run"),
        store.cost("24h", "step"),
        store.workspace("30d"),
        store.run("run-1-4cb56394"),
        loop_metrics.projects(store, "24h"),
        loop_metrics.loops(store, "24h", None, by="build"),
        loop_metrics.loops(store, "24h", "fixture", by="step"),
        loop_metrics.tools(store, "24h", None, by="build"),
    ]

    found = [(p, m) for a in answers for p, m in walk(a)]

    assert len(found) > 100
    bad = [
        p
        for p, m in found
        if m.get("unit") not in ("ms", "usd", "tokens", "share", "count")
        or m.get("better") not in ("up", "down", "neither")
    ]
    assert bad == []


def test_the_groups_include_the_three_loop_and_tool_endpoints():
    assert {"projects", "loops", "tools", "report"} <= set(GROUPS)


def _with_failing_ci(run_id: str, check: str) -> dict:
    """Run 1 with its implement step run again after a CI watch that saw `check` failing."""
    ci = copy.deepcopy(record("run-1-4cb56394"))
    ci["run_id"] = run_id
    steps = ci["steps"]
    watch = {**copy.deepcopy(steps[-3]), "step": "watch_ci", "feedback": None}
    watch["detail"] = {"checks": [{"name": check, "state": "failing"}]}
    fix = {**copy.deepcopy(steps[8]), "iteration": 3, "feedback": None}
    steps[-1:-1] = [watch, fix]
    return ci


def test_the_project_report_names_a_failing_ci_check_and_the_targets_file_it_points_to(store):
    store.index("run-ci", _with_failing_ci("run-ci", "lint"), [])

    answer = loop_metrics.report(store, "24h", "fixture")

    # Design story 14's proof: a failing CI check and the layer's targets.yaml.
    assert "Cause `lint`: 1." in answer["markdown"]
    assert "verify list of the layer's `targets.yaml`" in answer["markdown"]
    assert "Name the files the change touches." in answer["markdown"]
    ci = next(f for f in answer["findings"] if f["name"] == "ci_fix")
    assert ci["causes"] == [{"name": "lint", "count": 1}]
    assert "targets.yaml" in ci["points_to"]


def test_the_report_flags_a_refusal_rule_and_lists_an_unused_tool(store):
    repeated = copy.deepcopy(record("run-6-e5a58b29"))
    repeated["run_id"] = "run-6-repeat"
    repeated["steps"][3]["tool_use"]["refused"]["guard:--no-preserve-root"] = 3
    store.index("run-6-repeat", repeated, [])

    answer = loop_metrics.report(store, "24h", "fixture")

    assert "Flagged: 3 or more in one run" in answer["markdown"]
    assert {"kind": "refusal", "name": "guard:--no-preserve-root"}.items() <= next(
        f for f in answer["findings"] if f["kind"] == "refusal" and "guard" in f["name"]
    ).items()
    assert "agent `observer`" in answer["markdown"]


def test_the_report_of_an_unknown_project_lists_the_known_ones(store):
    with pytest.raises(loop_metrics.UnknownProject):
        loop_metrics.report(store, "24h", "nope")


def test_a_retry_that_succeeded_counts_and_its_tokens_add_only_when_the_gateway_did_not_count_them():
    """Metrics story 15 (#226): a row that returned on its second attempt is one retry. Tokens of the attempts before it add
    unless the gateway's ledger total already put them on the row."""
    run = copy.deepcopy(record("run-6-e5a58b29"))
    rows = [r for r in run["steps"] if r["step"] == "implement"]
    rows[0]["attempts"] = 3
    rows[0]["detail"]["attempts_usage"] = [
        {"attempt": 1, "tokens": 1_200, "error": "the runner restarted while the job ran"},
        {"attempt": 2, "tokens": 500, "error": "x", "counted": True},
    ]
    filled = MetricsStore(clock=clock)
    filled.index("run-6-e5a58b29", run, [])

    answer = loop_metrics.loops(filled, "30d", None)

    assert kinds(answer)["retry"]["loops"]["value"] == 2
    assert answer["tokens_on_retried_attempts"]["value"] == 1_200
    assert "note" not in kinds(answer)["retry"]
