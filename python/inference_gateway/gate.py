import asyncio
from collections import deque


class Gate:
    """A first-come first-served limit on how many model calls run at once.

    A waiter that gives up (a timeout, or a client that went away) leaves the queue without taking a slot,
    and a slot is only ever handed to a waiter that is still there.
    """

    def __init__(self, max_concurrent: int) -> None:
        self.max_concurrent = max_concurrent
        self.in_flight = 0
        self._waiters: deque[asyncio.Future[None]] = deque()

    @property
    def queued(self) -> int:
        return len(self._waiters)

    async def acquire(self, timeout_s: float) -> bool:
        if self.in_flight < self.max_concurrent and not self._waiters:
            self.in_flight += 1
            return True
        waiter: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self._waiters.append(waiter)
        try:
            await asyncio.wait_for(asyncio.shield(waiter), timeout_s)
        except (TimeoutError, asyncio.CancelledError) as err:
            if waiter.done() and not waiter.cancelled():
                # The slot was handed over in the same instant the wait ended, so give it back.
                self.release()
            else:
                waiter.cancel()
                self._drop(waiter)
            if isinstance(err, asyncio.CancelledError):
                raise
            return False
        return True

    def release(self) -> None:
        self.in_flight -= 1
        self.wake()

    def wake(self) -> None:
        """Hands free slots to the oldest waiters. Also called when the limit is raised."""
        while self._waiters and self.in_flight < self.max_concurrent:
            waiter = self._waiters.popleft()
            if waiter.done():
                continue
            self.in_flight += 1
            waiter.set_result(None)

    def _drop(self, waiter: asyncio.Future[None]) -> None:
        try:
            self._waiters.remove(waiter)
        except ValueError:
            pass
