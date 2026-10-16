import asyncio

from inference_gateway.gate import Gate


async def test_waiters_get_the_slot_in_arrival_order():
    gate = Gate(1)
    assert await gate.acquire(1)
    got: list[int] = []

    async def wait(n: int):
        assert await gate.acquire(5)
        got.append(n)

    tasks = [asyncio.create_task(wait(n)) for n in (1, 2, 3)]
    await asyncio.sleep(0)
    assert gate.queued == 3
    for _ in range(3):
        gate.release()
        await asyncio.sleep(0)
    await asyncio.gather(*tasks)

    assert got == [1, 2, 3]


async def test_a_waiter_that_times_out_leaves_without_taking_a_slot():
    gate = Gate(1)
    await gate.acquire(1)

    assert await gate.acquire(0.05) is False

    assert gate.queued == 0 and gate.in_flight == 1
    gate.release()
    assert gate.in_flight == 0


async def test_a_cancelled_waiter_leaves_the_queue_and_the_next_one_is_served():
    gate = Gate(1)
    await gate.acquire(1)
    doomed = asyncio.create_task(gate.acquire(5))
    next_up = asyncio.create_task(gate.acquire(5))
    await asyncio.sleep(0)

    doomed.cancel()
    await asyncio.sleep(0)
    gate.release()

    assert await next_up is True
    assert gate.in_flight == 1 and gate.queued == 0


async def test_raising_the_cap_wakes_the_queue():
    gate = Gate(1)
    await gate.acquire(1)
    waiter = asyncio.create_task(gate.acquire(5))
    await asyncio.sleep(0)

    gate.max_concurrent = 2
    gate.wake()

    assert await waiter is True and gate.in_flight == 2
