"""In-process TTL cache for shared, non-personal read endpoints (see CACHING_REPORT.md).

Rules enforced by the callers:
- Only data that is identical for every caller allowed to read it is cached. Per-user or session data
  (/auth/me, /profiles/me, /users/{id}) never goes through this module.
- Every entry expires (TTL); every write to the underlying store calls ``invalidate()`` for its namespace.
- The cache lives in one process. Production runs a single uvicorn worker (docker-compose.prod.yml); with
  several workers each would hold its own copy, and invalidation would need a shared store such as Redis.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Hashable
from threading import Lock
from typing import Any

Clock = Callable[[], float]


class TTLCache:
    """Small thread-safe dict cache with per-namespace TTL, bounded size and explicit invalidation."""

    def __init__(self, namespace: str, ttl_seconds: float, max_entries: int = 256, clock: Clock = time.monotonic):
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive: every cached value must expire")
        self.namespace = namespace
        self.ttl_seconds = ttl_seconds
        self.max_entries = max_entries
        self._clock = clock
        self._entries: dict[Hashable, tuple[float, Any]] = {}
        self._lock = Lock()
        self._generation = 0  # bumped by invalidate(): results computed before a write are not stored
        self.hits = 0
        self.misses = 0

    def get_or_set(self, key: Hashable, factory: Callable[[], Any]) -> Any:
        now = self._clock()
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None and entry[0] > now:
                self.hits += 1
                return entry[1]
            generation = self._generation
        # Computed outside the lock: a slow query must not block hits on other keys.
        value = factory()
        with self._lock:
            self.misses += 1
            if generation != self._generation:
                return value  # a write happened meanwhile: serve this result but do not cache it
            if len(self._entries) >= self.max_entries:
                self._entries.pop(next(iter(self._entries)))  # drop the oldest insertion
            self._entries[key] = (self._clock() + self.ttl_seconds, value)
        return value

    def invalidate(self) -> None:
        with self._lock:
            self._generation += 1
            self._entries.clear()

    def __len__(self) -> int:
        return len(self._entries)


REGISTRY: dict[str, TTLCache] = {}


def register(namespace: str, ttl_seconds: float, max_entries: int = 256) -> TTLCache:
    cache = TTLCache(namespace, ttl_seconds, max_entries)
    REGISTRY[namespace] = cache
    return cache


def clear_all() -> None:
    for cache in REGISTRY.values():
        cache.invalidate()
