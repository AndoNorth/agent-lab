from inference_gateway.ledger import Ledger, step_of

from .conftest import stack_of

DAY = 86_400


def test_a_step_is_read_off_any_job_id_of_the_form_run_step_number():
    # Intent: story 5 of docs/system-design/metrics.md widens the step column to every step name.
    assert step_of("run-1-4cb56394-plan-2") == "plan"
    assert step_of("run-1-4cb56394-investigate-1") == "investigate"
    assert step_of("run-1-4cb56394-watch_ci-3") == "watch_ci"
    assert step_of("no-number") == ""


async def test_calls_come_in_pages_that_follow_the_cursor_and_skip_nothing(stack):
    for job in ("run-1-plan-1", "run-1-shape-1", "run-1-implement-1"):
        await stack.allow(job=job)
        await stack.call(job=job)

    first = (await stack.admin("GET", "/usage/calls?limit=2")).json()
    second = (await stack.admin("GET", f"/usage/calls?limit=2&after={first['next_after']}")).json()

    assert [c["step"] for c in first["calls"]] == ["plan", "shape"]
    assert [c["step"] for c in second["calls"]] == ["implement"]
    assert second["next_after"] is None
    assert second["calls"][0] == {
        "id": 3,
        "ts": 1_000_000.0,
        "run_id": "run-1",
        "job_id": "run-1-implement-1",
        "step": "implement",
        "model": "mock/fixed",
        "input_tokens": 100,
        "output_tokens": 50,
        "status": 200,
        "estimated": False,
    }


async def test_calls_since_a_time_leave_out_earlier_ones(stack, clock):
    await stack.allow()
    await stack.call()
    clock.now += 600
    await stack.call()

    late = (await stack.admin("GET", f"/usage/calls?since={clock.now}")).json()

    assert [c["ts"] for c in late["calls"]] == [clock.now]


async def test_calls_need_the_integration_key(stack):
    assert (await stack.client.get("/usage/calls")).status_code == 403


def test_delete_before_removes_only_older_calls_and_keeps_allowances(tmp_path):
    now = [100 * DAY]
    ledger = Ledger(str(tmp_path / "l.db"), lambda: now[0])
    ledger.set_allowance("r", "r-plan-1", 500)
    ledger.record("r", "r-plan-1", "m", 10, 5, 200, False)
    now[0] += 31 * DAY
    ledger.record("r", "r-plan-2", "m", 20, 5, 200, False)

    deleted = ledger.delete_before(now[0] - 30 * DAY)

    assert deleted == 1
    assert [c["job_id"] for c in ledger.calls_page(0, 0, 10)] == ["r-plan-2"]
    assert ledger.allowance("r", "r-plan-1") == 500


async def test_the_gateway_deletes_calls_past_the_retention_on_start(tmp_path, upstream, clock):
    old = Ledger(str(tmp_path / "gateway.db"), lambda: clock.now - 40 * DAY)
    old.record("run-0", "run-0-plan-1", "m", 10, 5, 200, False)
    old.close()
    fresh = Ledger(str(tmp_path / "gateway.db"), lambda: clock.now - 5 * DAY)
    fresh.record("run-0", "run-0-implement-1", "m", 10, 5, 200, False)
    fresh.close()

    async with stack_of(tmp_path, upstream, clock, metrics_retention_days=30) as stack:
        kept = (await stack.admin("GET", "/usage/calls")).json()["calls"]

    assert [c["job_id"] for c in kept] == ["run-0-implement-1"]
