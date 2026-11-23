import secrets
import time
from collections.abc import Callable


class SecretStore:
    """Holds secrets in memory behind single-use handles, so a secret never enters workflow history."""

    def __init__(
        self,
        ttl_s: float = 600,
        clock: Callable[[], float] = time.monotonic,
        max_items: int = 100,
    ) -> None:
        self._ttl_s = ttl_s
        self._clock = clock
        self._max_items = max_items
        self._items: dict[str, tuple[str, float]] = {}

    @property
    def ttl_s(self) -> float:
        return self._ttl_s

    def _sweep(self) -> None:
        now = self._clock()
        for handle in [h for h, (_, exp) in self._items.items() if exp <= now]:
            del self._items[handle]

    def put(self, value: str) -> str:
        self._sweep()
        if len(self._items) >= self._max_items:
            raise OverflowError("secret store is full")
        handle = secrets.token_urlsafe(24)
        self._items[handle] = (value, self._clock() + self._ttl_s)
        return handle

    def redeem(self, handle: str) -> str | None:
        self._sweep()
        item = self._items.pop(handle, None)
        return item[0] if item else None

    def expires_in(self, handle: str) -> float | None:
        self._sweep()
        item = self._items.get(handle)
        return item[1] - self._clock() if item else None
