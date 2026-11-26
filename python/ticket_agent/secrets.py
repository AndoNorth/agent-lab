import secrets
import time
from collections.abc import Callable

MAX_USES = 20
MAX_TTL_S = 3600


class SecretStore:
    """Holds secrets in memory behind limited-use handles (one use by default), so a secret never enters workflow history."""

    def __init__(
        self,
        ttl_s: float = 600,
        clock: Callable[[], float] = time.monotonic,
        max_items: int = 100,
    ) -> None:
        self._ttl_s = ttl_s
        self._clock = clock
        self._max_items = max_items
        self._items: dict[str, list] = {}

    @property
    def ttl_s(self) -> float:
        return self._ttl_s

    def _sweep(self) -> None:
        now = self._clock()
        for handle in [h for h, (_, exp, _) in self._items.items() if exp <= now]:
            del self._items[handle]

    def put(self, value: str, uses: int = 1, ttl_s: float | None = None) -> str:
        if not 1 <= uses <= MAX_USES or (ttl_s is not None and not 0 < ttl_s <= MAX_TTL_S):
            raise ValueError("uses or ttl_s out of range")
        self._sweep()
        if len(self._items) >= self._max_items:
            raise OverflowError("secret store is full")
        handle = secrets.token_urlsafe(24)
        ttl = self._ttl_s if ttl_s is None else ttl_s
        self._items[handle] = [value, self._clock() + ttl, uses]
        return handle

    def redeem(self, handle: str) -> str | None:
        self._sweep()
        item = self._items.get(handle)
        if not item:
            return None
        item[2] -= 1
        if item[2] <= 0:
            del self._items[handle]
        return item[0]

    def revoke(self, handle: str) -> bool:
        """Drops a handle that may still hold uses. False when it was already spent, expired or unknown."""
        return self._items.pop(handle, None) is not None

    def uses_left(self, handle: str) -> int | None:
        self._sweep()
        item = self._items.get(handle)
        return item[2] if item else None

    def expires_in(self, handle: str) -> float | None:
        self._sweep()
        item = self._items.get(handle)
        return item[1] - self._clock() if item else None
