"""Expiring key-value storage and per-visitor rate limits.

MemoryStore keeps everything in this process (the station's own web server,
and tests). The Vercel relay uses the same interface backed by Upstash Redis
(see relay_server.UpstashStore), so the limits behave identically in both.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Protocol


class Store(Protocol):
    def get(self, key: str) -> str | None: ...
    def set(self, key: str, value: str, ex: int, nx: bool = False) -> bool: ...
    def delete(self, key: str) -> None: ...
    def incr(self, key: str, ex: int) -> int: ...


class MemoryStore:
    """Thread-safe dict with expiry. Values are strings, like Redis."""

    def __init__(self, clock: Callable[[], float] = time.time):
        self.clock = clock
        self._data: dict[str, tuple[str, float]] = {}
        self._lock = threading.Lock()

    def _live(self, key: str) -> str | None:
        item = self._data.get(key)
        if item is None:
            return None
        if self.clock() >= item[1]:
            del self._data[key]
            return None
        return item[0]

    def get(self, key: str) -> str | None:
        with self._lock:
            return self._live(key)

    def set(self, key: str, value: str, ex: int, nx: bool = False) -> bool:
        with self._lock:
            if nx and self._live(key) is not None:
                return False
            self._data[key] = (value, self.clock() + ex)
            return True

    def delete(self, key: str) -> None:
        with self._lock:
            self._data.pop(key, None)

    def incr(self, key: str, ex: int) -> int:
        with self._lock:
            count = int(self._live(key) or 0) + 1
            self._data[key] = (str(count), self.clock() + ex)
            return count


# (limit, window in seconds) per visitor
BAD_CODE = (10, 600)     # wrong or expired codes: makes guessing a code hopeless
SEND = (20, 600)         # pictures sent
REQUEST = (600, 600)     # everything, including the page checking a print's progress


class RateLimiter:
    """Fixed-window counters per visitor (IP address) and kind of request."""

    def __init__(self, store: Store, clock: Callable[[], float] = time.time, prefix: str = "tty:rl:"):
        self.store = store
        self.clock = clock
        self.prefix = prefix

    def _key(self, kind: str, ip: str, window: int) -> str:
        return f"{self.prefix}{kind}:{ip}:{int(self.clock() // window)}"

    def hit(self, kind: str, ip: str, rule: tuple[int, int]) -> bool:
        """Count one request. True if this one is over the limit."""
        limit, window = rule
        return self.store.incr(self._key(kind, ip, window), window) > limit

    def over(self, kind: str, ip: str, rule: tuple[int, int]) -> bool:
        """True if the limit is already used up, without counting."""
        limit, window = rule
        return int(self.store.get(self._key(kind, ip, window)) or 0) >= limit
