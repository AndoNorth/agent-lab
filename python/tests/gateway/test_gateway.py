import asyncio

import pytest

from .conftest import KEY, stack_of

STOP = 402


async def test_a_plain_reply_is_routed_by_prefix_and_counted(stack):
    await stack.allow()

    reply = await stack.call("mock/fixed")

    assert reply.status_code == 200
    assert reply.json()["content"][0]["text"] == "hello"
    sent = stack.up.calls[0]
    # The prefix is stripped, so the model server only sees its own id, and the run header is not forwarded.
    assert sent["which"] == "mock" and sent["body"]["model"] == "fixed"
    usage = (await stack.admin("GET", "/runs/run-1/usage?job_id=run-1-plan-1")).json()
    assert usage == {
        "run_id": "run-1",
        "job_id": "run-1-plan-1",
        "input_tokens": 100,
        "output_tokens": 50,
        "requests": 1,
        "estimated": False,
    }


async def test_every_provider_prefix_has_its_own_upstream_and_only_anthropic_gets_the_key(stack):
    await stack.allow()

    await stack.call("ollama/hf.co/org/name:Q4")
    await stack.call("anthropic/claude-haiku-5-5", headers={"x-api-key": "placeholder"})

    ollama, anthropic = stack.up.calls
    assert ollama["which"] == "ollama" and ollama["body"]["model"] == "hf.co/org/name:Q4"
    assert "x-api-key" not in ollama["headers"]
    assert anthropic["which"] == "anthropic" and anthropic["body"]["model"] == "claude-haiku-5-5"
    assert anthropic["headers"]["x-api-key"] == "sk-ant-real"


async def test_an_unknown_prefix_is_a_terminal_400(stack):
    await stack.allow()

    reply = await stack.call("gpt/4")

    assert reply.status_code == 400
    assert "unknown provider" in reply.json()["error"]["message"]
    assert stack.up.calls == []


async def test_a_streamed_reply_reads_input_from_the_start_and_output_from_the_last_delta(stack):
    await stack.allow()
    stack.up.mode = "stream"

    reply = await stack.call(stream=True)

    assert reply.status_code == 200 and "message_stop" in reply.text
    usage = (await stack.admin("GET", "/runs/run-1/usage")).json()
    assert (usage["input_tokens"], usage["output_tokens"], usage["estimated"]) == (200, 40, False)


async def test_a_client_that_leaves_mid_stream_aborts_the_upstream_and_is_counted_as_an_estimate(
    stack,
):
    await stack.allow()
    stack.up.mode = "stream-slow"

    async with stack.client.stream(
        "POST",
        "/v1/messages",
        headers={"X-Run-Id": "run-1", "X-Job-Id": "run-1-plan-1"},
        json={"model": "mock/fixed", "stream": True, "messages": []},
    ) as reply:
        chunks = reply.aiter_raw()
        await anext(chunks)
        await asyncio.sleep(0.2)
    for _ in range(100):
        if stack.gateway.gate.in_flight == 0 and stack.up.aborted:
            break
        await asyncio.sleep(0.05)

    assert stack.up.aborted == 1
    assert stack.gateway.gate.in_flight == 0
    usage = (await stack.admin("GET", "/runs/run-1/usage")).json()
    # The input count was seen, and the output is a guess from the text that went by (40 characters, 10 tokens).
    assert (usage["input_tokens"], usage["output_tokens"], usage["estimated"]) == (200, 10, True)


async def test_an_upstream_that_would_gzip_is_asked_for_a_plain_reply_so_its_usage_is_counted(
    stack,
):
    await stack.allow()
    stack.up.compress = True

    reply = await stack.call("mock/fixed")

    assert reply.json()["content"][0]["text"] == "hello"
    usage = (await stack.admin("GET", "/runs/run-1/usage?job_id=run-1-plan-1")).json()
    assert (usage["input_tokens"], usage["output_tokens"], usage["estimated"]) == (100, 50, False)


async def test_a_reply_with_no_usage_is_estimated_from_text_length(stack):
    await stack.allow()
    stack.up.usage = None
    stack.up.text = "x" * 400

    await stack.call()

    usage = (await stack.admin("GET", "/runs/run-1/usage")).json()
    assert (
        usage["output_tokens"] == 100 and usage["input_tokens"] > 0 and usage["estimated"] is True
    )


async def test_a_call_with_no_allowance_is_refused_with_the_stop_status(stack):
    reply = await stack.call()

    assert reply.status_code == STOP
    assert "[gateway:no_allowance]" in reply.json()["error"]["message"]
    assert stack.up.calls == []


async def test_the_allowance_is_set_once_so_a_retry_cannot_reset_it(stack):
    first = await stack.allow(tokens=500)
    again = await stack.allow(tokens=90_000)

    assert first["tokens"] == 500 and again["tokens"] == 500


async def test_a_call_that_ends_over_the_allowance_keeps_its_result_and_the_next_is_refused(stack):
    await stack.allow(tokens=120)

    first = await stack.call()
    second = await stack.call()

    assert first.status_code == 200
    assert second.status_code == STOP
    message = second.json()["error"]["message"]
    assert "150 of 120" in message and "[gateway:budget]" in message
    assert len(stack.up.calls) == 1


async def test_an_allowance_belongs_to_its_run(stack):
    await stack.allow(run="run-1", job="job-a")

    assert (await stack.call(run="run-2", job="job-a")).status_code == STOP


async def test_a_full_token_window_refuses_with_429_and_a_wait_and_shows_blocked_until(
    stack, clock
):
    await stack.admin("PUT", "/limits", json={"tokens_per_minute": 100})
    await stack.allow()
    await stack.call()  # 150 tokens, over the limit of 100

    status = (await stack.admin("GET", "/status")).json()
    assert status["window_tokens"] == 150 and status["blocked_until"].startswith(
        "1970-01-12T13:47:40"
    )
    refused = await stack.call()
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "60"
    assert "[gateway:rate_limit]" in refused.json()["error"]["message"]

    clock.now += 61
    assert (await stack.admin("GET", "/status")).json()["blocked_until"] is None
    assert (await stack.call()).status_code == 200


async def test_a_harness_gets_the_stop_status_for_a_full_window_because_it_retries_a_429(stack):
    await stack.admin("PUT", "/limits", json={"tokens_per_minute": 100})
    await stack.allow()
    await stack.call()

    refused = await stack.call(harness=True)

    assert refused.status_code == STOP
    assert "[gateway:rate_limit]" in refused.json()["error"]["message"]


async def test_raising_the_limit_clears_the_block_at_once(stack):
    await stack.admin("PUT", "/limits", json={"tokens_per_minute": 100})
    await stack.allow()
    await stack.call()
    assert (await stack.admin("GET", "/status")).json()["blocked_until"] is not None

    await stack.admin("PUT", "/limits", json={"tokens_per_minute": 100_000})

    assert (await stack.admin("GET", "/status")).json()["blocked_until"] is None


async def test_the_window_is_rebuilt_from_the_ledger_after_a_restart(tmp_path, upstream, clock):
    async with stack_of(tmp_path, upstream, clock, tpm_limit=100) as first:
        await first.allow()
        await first.call()
        blocked = (await first.admin("GET", "/status")).json()["blocked_until"]
    async with stack_of(tmp_path, upstream, clock, tpm_limit=100) as second:
        status = (await second.admin("GET", "/status")).json()
        allowance = (await second.allow(tokens=5))["tokens"]

    assert status["blocked_until"] == blocked and status["window_tokens"] == 150
    assert allowance == 10_000  # the allowance survived the restart too


async def test_calls_queue_in_order_up_to_the_concurrency_cap(stack):
    await stack.allow()
    stack.up.hold.clear()
    order: list[int] = []

    async def go(n: int):
        reply = await stack.call()
        order.append(n)
        return reply

    first = asyncio.create_task(go(1))
    await stack.up.started.wait()
    second = asyncio.create_task(go(2))
    await asyncio.sleep(0.1)
    third = asyncio.create_task(go(3))
    for _ in range(100):
        if (await stack.admin("GET", "/status")).json()["queued"] == 2:
            break
        await asyncio.sleep(0.05)
    status = (await stack.admin("GET", "/status")).json()
    assert (status["in_flight"], status["queued"]) == (1, 2)

    stack.up.hold.set()
    await asyncio.gather(first, second, third)

    assert order == [1, 2, 3]
    assert (await stack.admin("GET", "/status")).json()["in_flight"] == 0


async def test_a_call_that_waits_too_long_for_a_slot_gets_429_without_a_block(
    tmp_path, upstream, clock
):
    async with stack_of(tmp_path, upstream, clock, queue_wait_s=0.3) as stack:
        await stack.allow()
        upstream.hold.clear()
        holder = asyncio.create_task(stack.call())
        await upstream.started.wait()

        refused = await stack.call()
        upstream.hold.set()
        await holder
        blocked = (await stack.admin("GET", "/status")).json()["blocked_until"]

    assert refused.status_code == 429
    assert "retry-after" not in refused.headers
    assert blocked is None


async def test_an_upstream_that_sends_nothing_is_cut_and_frees_its_slot(tmp_path, upstream, clock):
    async with stack_of(tmp_path, upstream, clock, upstream_timeout_s=0.3) as stack:
        await stack.allow()
        upstream.mode = "stall"

        plain = await stack.call()
        harness = await stack.call(harness=True)
        in_flight = stack.gateway.gate.in_flight

    assert plain.status_code == 504
    # Claude Code retries a 504 for minutes, so the harness is stopped with the status it does not retry.
    assert (
        harness.status_code == STOP
        and "[gateway:upstream_timeout]" in harness.json()["error"]["message"]
    )
    assert in_flight == 0


async def test_admin_routes_need_the_integration_key_and_the_model_route_does_not(stack):
    for method, path in [
        ("GET", "/status"),
        ("PUT", "/limits"),
        ("PUT", "/runs/r/allowance"),
        ("GET", "/runs/r/usage"),
    ]:
        reply = await stack.client.request(method, path, json={})
        assert reply.status_code == 403 and reply.json() == {"error": "forbidden"}
    wrong = await stack.client.get("/status", headers={"X-Integration-Key": "nope"})
    assert wrong.status_code == 403
    assert (
        await stack.call()
    ).status_code == STOP  # reached the route, then refused for want of an allowance


async def test_an_anthropic_model_without_a_key_stops_the_startup_naming_the_variable(
    tmp_path, upstream, clock
):
    from inference_gateway.app import create_app
    from inference_gateway.config import Settings
    from providers.model import ModelConfigError

    settings = Settings(
        str(tmp_path / "g.db"),
        KEY,
        1000,
        1,
        1.0,
        1.0,
        {"AIATM_MODEL_PLAN": "anthropic/claude-haiku-5-5"},
    )
    app = create_app(settings, {})

    with pytest.raises(ModelConfigError, match="ANTHROPIC_API_KEY"):
        async with app.router.lifespan_context(app):
            pass
