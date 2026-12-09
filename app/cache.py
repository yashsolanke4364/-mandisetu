"""A small thread-safe TTL cache.

Used for the two calls that are slow and repeat constantly: the live price feed
and advisor answers.  Deliberately tiny and dependency-free — an LRU with a
clock, nothing more — because a cache nobody can read the source of is a cache
nobody can debug at 2 a.m.

The clock is injectable, so expiry is tested by advancing a fake clock rather
than by sleeping.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Generic, TypeVar

K = TypeVar("K")
V = TypeVar("V")

__all__ = ["TTLCache"]


class TTLCache(Generic[K, V]):
    """Least-recently-used cache whose entries expire after ``ttl_seconds``."""

    __slots__ = ("_ttl", "_max_entries", "_clock", "_store", "_lock", "hits", "misses")

    def __init__(
        self,
        *,
        ttl_seconds: float,
        max_entries: int = 512,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if ttl_seconds < 0:
            raise ValueError("ttl_seconds must be non-negative")
        if max_entries < 1:
            raise ValueError("max_entries must be at least 1")
        self._ttl = ttl_seconds
        self._max_entries = max_entries
        self._clock = clock
        self._store: OrderedDict[K, tuple[float, V]] = OrderedDict()
        self._lock = threading.Lock()
        self.hits = 0
        self.misses = 0

    def get(self, key: K) -> V | None:
        """Return the live value for ``key``, or ``None`` if absent or expired."""
        now = self._clock()
        with self._lock:
            entry = self._store.get(key)
            if entry is None:
                self.misses += 1
                return None
            expires_at, value = entry
            if expires_at <= now:
                del self._store[key]
                self.misses += 1
                return None
            self._store.move_to_end(key)
            self.hits += 1
            return value

    def set(self, key: K, value: V) -> None:
        """Insert or refresh ``key``, evicting the least recently used entry."""
        if self._ttl == 0:
            return
        with self._lock:
            self._store[key] = (self._clock() + self._ttl, value)
            self._store.move_to_end(key)
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._store.clear()

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {
                "entries": len(self._store),
                "hits": self.hits,
                "misses": self.misses,
                "max_entries": self._max_entries,
            }
